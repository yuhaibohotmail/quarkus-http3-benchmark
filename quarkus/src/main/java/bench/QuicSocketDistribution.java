package bench;

import io.quarkus.vertx.http.HttpServerConfigCustomizer;
import io.vertx.core.http.HttpServerConfig;
import io.vertx.core.net.ServerSSLOptions;
import jakarta.enterprise.context.ApplicationScoped;

@ApplicationScoped
public class QuicSocketDistribution implements HttpServerConfigCustomizer {
    @Override
    public void customizeHttpsServer(HttpServerConfig config, ServerSSLOptions sslOptions) {
        if (Boolean.getBoolean("bench.quic-load-balanced")) {
            config.getQuicConfig().setLoadBalanced(true);
        }
    }
}
