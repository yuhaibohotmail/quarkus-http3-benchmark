package main

import (
	"bytes"
	"cmp"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"math"
	"net"
	"net/http"
	"net/http/pprof"
	"os"
	"os/exec"
	runtimeprofile "runtime/pprof"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/quic-go/quic-go"
	"github.com/quic-go/quic-go/http3"
)

var payload = bytes.Repeat([]byte("x"), 1024)

func main() {
	log.SetFlags(0)
	if len(os.Args) < 2 {
		log.Fatal("usage: httpbench serve|load|diagnose [flags]")
	}
	var err error
	switch os.Args[1] {
	case "serve":
		err = serve(os.Args[2:])
	case "load":
		err = load(os.Args[2:])
	case "diagnose":
		err = diagnose(os.Args[2:])
	default:
		err = fmt.Errorf("unknown command %q", os.Args[1])
	}
	if err != nil {
		log.Fatal(err)
	}
}

func serve(args []string) error {
	flags := flag.NewFlagSet("serve", flag.ContinueOnError)
	address := flags.String("listen", "127.0.0.1:28443", "TCP and UDP listen address")
	profileAddress := flags.String("profile-listen", "", "loopback TCP address for CPU profiling")
	certFile := flags.String("cert", "bench.crt", "certificate PEM")
	keyFile := flags.String("key", "bench.key", "private key PEM")
	if err := flags.Parse(args); err != nil {
		return err
	}
	cert, err := tls.LoadX509KeyPair(*certFile, *keyFile)
	if err != nil {
		return err
	}
	tlsConfig := &tls.Config{Certificates: []tls.Certificate{cert}, MinVersion: tls.VersionTLS13}
	handler := http.NewServeMux()
	respond := func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/octet-stream")
		w.Header().Set("Content-Length", "1024")
		_, _ = w.Write(payload)
	}
	handler.HandleFunc("GET /fast", respond)
	handler.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		err := exec.CommandContext(r.Context(), "pgrep", "-x", "Runner.Worker").Run()
		var exitErr *exec.ExitError
		switch {
		case err == nil:
			w.WriteHeader(http.StatusServiceUnavailable)
		case errors.As(err, &exitErr) && exitErr.ExitCode() == 1:
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusInternalServerError)
		}
	})
	handler.HandleFunc("GET /wait20", func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(20 * time.Millisecond)
		respond(w, r)
	})

	tcp, err := net.Listen("tcp", *address)
	if err != nil {
		return err
	}
	defer tcp.Close()
	udp, err := net.ListenPacket("udp", *address)
	if err != nil {
		return err
	}
	defer udp.Close()

	tcpServer := http.Server{
		Handler: handler, TLSConfig: tlsConfig.Clone(),
		IdleTimeout: 60 * time.Second, ReadHeaderTimeout: 5 * time.Second,
	}
	quicServer := http3.Server{
		Handler: handler, TLSConfig: tlsConfig.Clone(), IdleTimeout: 60 * time.Second,
	}
	done := make(chan error, 3)
	if *profileAddress != "" {
		profileHost, _, err := net.SplitHostPort(*profileAddress)
		if err != nil || !net.ParseIP(profileHost).IsLoopback() {
			return errors.New("profile listener must use a loopback IP")
		}
		profileListener, err := net.Listen("tcp", *profileAddress)
		if err != nil {
			return err
		}
		defer profileListener.Close()
		profileHandler := http.NewServeMux()
		profileHandler.HandleFunc("GET /debug/pprof/profile", pprof.Profile)
		profileServer := &http.Server{Handler: profileHandler, ReadHeaderTimeout: 5 * time.Second}
		go func() { done <- profileServer.Serve(profileListener) }()
	}
	go func() { done <- tcpServer.ServeTLS(tcp, "", "") }()
	go func() { done <- quicServer.Serve(udp) }()
	log.Printf("listening on %s (TCP and UDP)", *address)
	return <-done
}

type workerResult struct {
	latencies []time.Duration
	successes int
	failures  int
	firstErr  error
}

type benchmarkResult struct {
	Protocol      string      `json:"protocol"`
	URL           string      `json:"url"`
	Connections   int         `json:"connections"`
	Dials         int64       `json:"connection_dials"`
	Streams       int         `json:"streams_per_connection"`
	Start         float64     `json:"start_unix"`
	End           float64     `json:"end_unix"`
	Seconds       float64     `json:"elapsed_seconds"`
	Success       int         `json:"success"`
	Errors        int         `json:"errors"`
	ClientRSSPeak int64       `json:"client_rss_peak_kib,omitempty"`
	ErrorExample  string      `json:"error_example,omitempty"`
	RPS           float64     `json:"rps"`
	P50           float64     `json:"p50_ms"`
	P95           float64     `json:"p95_ms"`
	P99           float64     `json:"p99_ms"`
	CPUTicks      *int64      `json:"cpu_ticks,omitempty"`
	LatencyBins   map[int]int `json:"latency_bins_100us,omitempty"`
}

func load(args []string) error {
	flags := flag.NewFlagSet("load", flag.ContinueOnError)
	protocol := flags.String("protocol", "h1", "h1, h2, or h3 (TLS only; negotiated protocol must match)")
	target := flags.String("url", "", "benchmark URL")
	certFile := flags.String("ca", "bench.crt", "trusted test certificate PEM")
	connections := flags.Int("connections", 16, "independent persistent connections")
	streams := flags.Int("streams", 1, "concurrent requests per connection")
	warmup := flags.Duration("warmup", 3*time.Second, "warmup duration")
	warmupGap := flags.Duration("warmup-gap", 0, "settling time after warmup before a scheduled measurement")
	duration := flags.Duration("duration", 8*time.Second, "measurement duration")
	profilePath := flags.String("cpu-profile", "", "write a CPU profile while measuring requests")
	preconnect := flags.Int("preconnect-batch", 0, "verify connections in batches before warming up (0 disables it)")
	measureAt := flags.Int64("measure-at-ms", 0, "synchronize the measurement start to this Unix time")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *protocol != "h1" && *protocol != "h2" && *protocol != "h3" {
		return errors.New("protocol must be h1, h2, or h3")
	}
	if *preconnect < 0 || *connections < 1 || *streams < 1 || (*protocol == "h1" && *streams != 1) || *warmup < 0 || *warmupGap < 0 || (*warmupGap > 0 && *measureAt <= 0) || *duration <= 0 {
		return errors.New("invalid connections, streams, warmup or duration")
	}
	probe, err := http.NewRequest(http.MethodGet, *target, nil)
	if err != nil || probe.URL.Scheme != "https" || probe.URL.Host == "" {
		return errors.New("provide an https:// benchmark URL")
	}
	cert, err := os.ReadFile(*certFile)
	if err != nil {
		return err
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(cert) {
		return errors.New("invalid CA file")
	}

	var dials atomic.Int64
	clients := make([]*http.Client, *connections)
	for i := range clients {
		tlsConfig := &tls.Config{RootCAs: pool, MinVersion: tls.VersionTLS13}
		client := &http.Client{
			Timeout: 5 * time.Second,
			CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
				return http.ErrUseLastResponse
			},
		}
		if *protocol == "h3" {
			transport := &http3.Transport{
				TLSClientConfig: tlsConfig, DisableCompression: true,
				Dial: func(ctx context.Context, address string, tlsConfig *tls.Config, config *quic.Config) (*quic.Conn, error) {
					dials.Add(1)
					return quic.DialAddrEarly(ctx, address, tlsConfig, config)
				},
			}
			defer transport.Close()
			client.Transport = transport
		} else {
			protocols := new(http.Protocols)
			protocols.SetHTTP1(*protocol == "h1")
			protocols.SetHTTP2(*protocol == "h2")
			dialer := &net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}
			transport := &http.Transport{
				Protocols: protocols, TLSClientConfig: tlsConfig, DisableCompression: true,
				MaxConnsPerHost: 1, MaxIdleConnsPerHost: 1, IdleConnTimeout: 30 * time.Second,
				DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
					dials.Add(1)
					return dialer.DialContext(ctx, network, address)
				},
			}
			defer transport.CloseIdleConnections()
			client.Transport = transport
		}
		clients[i] = client
	}

	want := map[string]string{"h1": "HTTP/1.1", "h2": "HTTP/2.0", "h3": "HTTP/3.0"}[*protocol]
	if *preconnect > 0 {
		prepared := runBatches(len(clients), *preconnect, func(index int) error {
			return checkResponse(clients[index], probe.Clone(context.Background()), want, make([]byte, len(payload)+1))
		})
		if prepared.Success != *connections {
			return fmt.Errorf("preconnect: %d/%d ready (%s)", prepared.Success, *connections, prepared.ErrorExample)
		}
	}
	var startAt time.Time
	if *measureAt > 0 {
		startAt = time.UnixMilli(*measureAt)
		warmAt := startAt.Add(-*warmup - *warmupGap)
		if time.Now().After(warmAt.Add(200 * time.Millisecond)) {
			return errors.New("preconnect finished too late for the scheduled warmup")
		}
		time.Sleep(time.Until(warmAt))
	}
	if *warmup > 0 {
		preflight := runPhase(clients, *streams, probe, want, *warmup, false, time.Time{})
		if preflight.Errors != 0 || preflight.Success < (*connections)*(*streams) {
			return fmt.Errorf("warmup: %d successes, %d errors (%s)", preflight.Success, preflight.Errors, preflight.ErrorExample)
		}
	}
	var profileFile *os.File
	if *profilePath != "" {
		profileFile, err = os.Create(*profilePath)
		if err != nil {
			return err
		}
		defer profileFile.Close()
		if err := runtimeprofile.StartCPUProfile(profileFile); err != nil {
			return err
		}
	}
	result := runPhase(clients, *streams, probe, want, *duration, true, startAt)
	if profileFile != nil {
		runtimeprofile.StopCPUProfile()
	}
	result.Protocol, result.URL = want, *target
	result.Connections, result.Streams = *connections, *streams
	result.Dials = dials.Load()
	if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
		return err
	}
	if result.Errors > 0 || result.Success == 0 {
		return errors.New("measurement had failed requests or no successes")
	}
	return nil
}

func runPhase(clients []*http.Client, streams int, request *http.Request, protocol string, duration time.Duration, record bool, startAt time.Time) benchmarkResult {
	ready := make(chan struct{})
	workers := make([]workerResult, len(clients)*streams)
	var group sync.WaitGroup
	var start, deadline time.Time
	for index := range workers {
		client := clients[index/streams]
		group.Go(func() {
			<-ready
			out := &workers[index]
			buffer := make([]byte, len(payload)+1)
			for {
				before := time.Now()
				if !before.Before(deadline) {
					return
				}
				err := checkResponse(client, request.Clone(context.Background()), protocol, buffer)
				if err != nil {
					out.failures++
					if out.firstErr == nil {
						out.firstErr = err
					}
					continue
				}
				out.successes++
				if record {
					out.latencies = append(out.latencies, time.Since(before))
				}
			}
		})
	}
	var cpuBefore int64
	if !startAt.IsZero() {
		time.Sleep(time.Until(startAt))
		cpuBefore = processCPUTicks()
	}
	start = time.Now()
	deadline = start.Add(duration)
	if !startAt.IsZero() {
		deadline = startAt.Add(duration)
	}
	var stopMemory chan struct{}
	var measuredMemory chan int64
	if record {
		stopMemory = make(chan struct{})
		measuredMemory = make(chan int64, 1)
		go func() { measuredMemory <- sampleRSS(stopMemory) }()
	}
	close(ready)
	group.Wait()
	end := time.Now()
	result := benchmarkResult{
		Start: float64(start.UnixNano()) / 1e9, End: float64(end.UnixNano()) / 1e9,
		Seconds: end.Sub(start).Seconds(),
	}
	if !startAt.IsZero() {
		if cpuAfter := processCPUTicks(); cpuBefore >= 0 && cpuAfter >= cpuBefore {
			delta := cpuAfter - cpuBefore
			result.CPUTicks = &delta
		}
	}
	for _, worker := range workers {
		result.Success += worker.successes
		result.Errors += worker.failures
		if worker.firstErr != nil && result.ErrorExample == "" {
			result.ErrorExample = worker.firstErr.Error()
		}
	}
	if record {
		close(stopMemory)
		result.ClientRSSPeak = <-measuredMemory
	}
	result.RPS = float64(result.Success) / result.Seconds
	if record && result.Success > 0 {
		samples := make([]time.Duration, 0, result.Success)
		for _, worker := range workers {
			samples = append(samples, worker.latencies...)
		}
		if !startAt.IsZero() {
			result.LatencyBins = make(map[int]int)
			for _, sample := range samples {
				result.LatencyBins[int((sample+100*time.Microsecond-1)/(100*time.Microsecond))]++
			}
		}
		slices.SortFunc(samples, cmp.Compare[time.Duration])
		percentile := func(p float64) float64 {
			index := int(math.Ceil(p*float64(len(samples)))) - 1
			return float64(samples[index]) / float64(time.Millisecond)
		}
		result.P50, result.P95, result.P99 = percentile(0.50), percentile(0.95), percentile(0.99)
	}
	return result
}

func processCPUTicks() int64 {
	data, err := os.ReadFile("/proc/self/stat")
	if err != nil {
		return -1
	}
	line := string(data)
	separator := strings.LastIndex(line, ") ")
	if separator < 0 {
		return -1
	}
	fields := strings.Fields(line[separator+2:])
	if len(fields) < 13 {
		return -1
	}
	user, userErr := strconv.ParseInt(fields[11], 10, 64)
	system, systemErr := strconv.ParseInt(fields[12], 10, 64)
	if userErr != nil || systemErr != nil {
		return -1
	}
	return user + system
}

func sampleRSS(stop <-chan struct{}) int64 {
	tick := time.NewTicker(250 * time.Millisecond)
	defer tick.Stop()
	var peak int64
	for {
		fields, err := os.ReadFile("/proc/self/status")
		if err == nil {
			_, rest, found := strings.Cut(string(fields), "\nVmRSS:")
			if found {
				size, _ := strconv.ParseInt(strings.Fields(rest)[0], 10, 64)
				peak = max(peak, size)
			}
		}
		select {
		case <-tick.C:
		case <-stop:
			return peak
		}
	}
}

func checkResponse(client *http.Client, request *http.Request, protocol string, buffer []byte) error {
	response, err := client.Do(request)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	n, err := io.ReadFull(response.Body, buffer)
	if response.Proto != protocol || response.TLS == nil || response.TLS.Version != tls.VersionTLS13 ||
		response.StatusCode != http.StatusOK || n != len(payload) || err != io.ErrUnexpectedEOF ||
		!bytes.Equal(buffer[:n], payload) {
		return fmt.Errorf("unexpected response: %s status=%d bytes=%d read=%v", response.Proto, response.StatusCode, n, err)
	}
	return nil
}
