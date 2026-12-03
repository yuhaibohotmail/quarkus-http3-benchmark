package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"flag"
	"math"
	"net"
	"net/http"
	"os"
	"slices"
	"sync"
	"time"

	"github.com/quic-go/quic-go"
	"github.com/quic-go/quic-go/http3"
)

type attempt struct {
	latency time.Duration
	err     error
}

type setupPhase struct {
	Start        float64 `json:"start_unix"`
	End          float64 `json:"end_unix"`
	Attempted    int     `json:"attempted"`
	Success      int     `json:"success"`
	Timeouts     int     `json:"timeouts"`
	P99          float64 `json:"p99_ms"`
	ErrorExample string  `json:"error_example,omitempty"`
}

type diagnosticResult struct {
	URL            string            `json:"url"`
	Connections    int               `json:"connections"`
	HandshakeBatch int               `json:"handshake_batch"`
	PrimeBatch     int               `json:"prime_batch"`
	Handshake      setupPhase        `json:"handshake"`
	Prime          setupPhase        `json:"prime"`
	Steady         []benchmarkResult `json:"steady"`
}

func diagnose(args []string) error {
	flags := flag.NewFlagSet("diagnose", flag.ContinueOnError)
	target := flags.String("url", "", "benchmark HTTPS URL")
	certFile := flags.String("ca", "bench.crt", "test certificate PEM")
	connections := flags.Int("connections", 512, "number of independent QUIC connections")
	handshakeBatch := flags.Int("handshake-batch", 16, "simultaneous handshakes")
	primeBatch := flags.Int("prime-batch", 16, "simultaneous first requests")
	duration := flags.Duration("duration", 6*time.Second, "high-concurrency measurement duration")
	requestTimeout := flags.Duration("timeout", 5*time.Second, "per-connection and per-request deadline")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *connections < 1 || *handshakeBatch < 1 || *primeBatch < 1 || *duration <= 0 || *requestTimeout <= 0 {
		return errors.New("invalid diagnostic settings")
	}
	request, err := http.NewRequest(http.MethodGet, *target, nil)
	if err != nil || request.URL.Scheme != "https" || request.URL.Port() == "" {
		return errors.New("provide an HTTPS URL with an explicit port")
	}
	cert, err := os.ReadFile(*certFile)
	if err != nil {
		return err
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(cert) {
		return errors.New("invalid diagnostic CA file")
	}
	tlsConfig := &tls.Config{
		RootCAs: pool, MinVersion: tls.VersionTLS13, NextProtos: []string{http3.NextProtoH3},
	}
	quicConfig := &quic.Config{HandshakeIdleTimeout: *requestTimeout, KeepAlivePeriod: 5 * time.Second}
	transport := &http3.Transport{DisableCompression: true}
	conns := make([]*quic.Conn, *connections)
	defer func() {
		for _, conn := range conns {
			if conn != nil {
				_ = conn.CloseWithError(0, "")
			}
		}
	}()
	out := diagnosticResult{
		URL: *target, Connections: *connections, HandshakeBatch: *handshakeBatch, PrimeBatch: *primeBatch,
	}
	out.Handshake = runBatches(len(conns), *handshakeBatch, func(i int) error {
		ctx, cancel := context.WithTimeout(context.Background(), *requestTimeout)
		defer cancel()
		conn, err := quic.DialAddr(ctx, request.URL.Host, tlsConfig, quicConfig)
		if err != nil {
			return err
		}
		conns[i] = conn
		return nil
	})
	const isolate = 600 * time.Millisecond
	time.Sleep(isolate)
	connected := make([]*quic.Conn, 0, len(conns))
	for _, conn := range conns {
		if conn != nil {
			connected = append(connected, conn)
		}
	}
	clients := make([]*http.Client, len(connected))
	out.Prime = runBatches(len(connected), *primeBatch, func(i int) error {
		client := &http.Client{
			Transport: transport.NewClientConn(connected[i]),
			Timeout:   *requestTimeout,
			CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
				return http.ErrUseLastResponse
			},
		}
		if err := checkResponse(client, request.Clone(context.Background()), "HTTP/3.0", make([]byte, len(payload)+1)); err != nil {
			return err
		}
		clients[i] = client
		return nil
	})
	if out.Handshake.Success == *connections && out.Prime.Success == *connections {
		if len(clients) > 128 {
			time.Sleep(isolate)
			low := runPhase(clients[:128], 1, request, "HTTP/3.0", 3*time.Second, true, time.Time{})
			low.Connections, low.Streams, low.Protocol = 128, 1, "HTTP/3.0"
			out.Steady = append(out.Steady, low)
		}
		time.Sleep(isolate)
		high := runPhase(clients, 1, request, "HTTP/3.0", *duration, true, time.Time{})
		high.Connections, high.Streams, high.Protocol = len(clients), 1, "HTTP/3.0"
		out.Steady = append(out.Steady, high)
	}
	return json.NewEncoder(os.Stdout).Encode(out)
}

func runBatches(size, batchSize int, action func(int) error) setupPhase {
	start := time.Now()
	results := make([]attempt, size)
	for offset := 0; offset < size; offset += batchSize {
		if offset > 0 {
			time.Sleep(25 * time.Millisecond)
		}
		var batch sync.WaitGroup
		ready := make(chan struct{})
		for index := offset; index < min(offset+batchSize, size); index++ {
			batch.Go(func() {
				<-ready
				begin := time.Now()
				err := action(index)
				results[index] = attempt{latency: time.Since(begin), err: err}
			})
		}
		close(ready)
		batch.Wait()
	}
	stop := time.Now()
	out := setupPhase{
		Start: float64(start.UnixNano()) / 1e9, End: float64(stop.UnixNano()) / 1e9, Attempted: size,
	}
	latencies := make([]time.Duration, 0, size)
	for _, sample := range results {
		if sample.err == nil {
			latencies = append(latencies, sample.latency)
			continue
		}
		var networkError net.Error
		if errors.Is(sample.err, context.DeadlineExceeded) ||
			(errors.As(sample.err, &networkError) && networkError.Timeout()) {
			out.Timeouts++
		}
		if out.ErrorExample == "" {
			out.ErrorExample = sample.err.Error()
		}
	}
	out.Success = len(latencies)
	if out.Success > 0 {
		slices.Sort(latencies)
		out.P99 = float64(latencies[int(math.Ceil(float64(len(latencies))*0.99))-1]) / float64(time.Millisecond)
	}
	return out
}
