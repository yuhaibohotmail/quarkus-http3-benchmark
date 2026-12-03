package bench;

import io.quarkus.vertx.web.Route;
import io.smallrye.common.annotation.RunOnVirtualThread;
import io.vertx.core.Context;
import io.vertx.core.Vertx;
import io.vertx.core.buffer.Buffer;
import io.vertx.ext.web.RoutingContext;

import java.util.Arrays;

public class FastRoute {
    private final Buffer payload = createPayload();

    @Route(path = "/fast", methods = Route.HttpMethod.GET)
    void fastReactive(RoutingContext context) {
        if (verifyThread(context, false)) {
            respond(context);
        }
    }

    @Route(path = "/fast-vt", methods = Route.HttpMethod.GET)
    @RunOnVirtualThread
    void fastVirtual(RoutingContext context) {
        if (verifyThread(context, true)) {
            respond(context);
        }
    }

    @Route(path = "/fast-loop-scheduled", methods = Route.HttpMethod.GET)
    void fastLoopScheduled(RoutingContext context) {
        Vertx.currentContext().runOnContext(ignored -> {
            if (verifyThread(context, false)) {
                respond(context);
            }
        });
    }

    @Route(path = "/fast-vt-write-on-loop", methods = Route.HttpMethod.GET)
    @RunOnVirtualThread
    void fastVirtualWriteOnLoop(RoutingContext context) {
        if (verifyThread(context, true)) {
            fastLoopScheduled(context);
        }
    }

    @Route(path = "/wait20", methods = Route.HttpMethod.GET)
    void waitReactive(RoutingContext context) {
        if (verifyThread(context, false)) {
            Vertx.currentContext().owner().setTimer(20, ignored -> respond(context));
        }
    }

    @Route(path = "/wait20-vt", methods = Route.HttpMethod.GET)
    @RunOnVirtualThread
    void waitVirtual(RoutingContext context) throws InterruptedException {
        if (verifyThread(context, true)) {
            Thread.sleep(20);
            respond(context);
        }
    }

    private static boolean verifyThread(RoutingContext context, boolean virtual) {
        boolean valid = virtual ? Thread.currentThread().isVirtual() : Context.isOnEventLoopThread();
        if (!valid) {
            context.response().setStatusCode(500).end("Unexpected handler thread");
        }
        return valid;
    }

    private void respond(RoutingContext context) {
        context.response()
            .putHeader("Content-Type", "application/octet-stream")
            .putHeader("Content-Length", "1024")
            .end(payload);
    }

    private static Buffer createPayload() {
        var bytes = new byte[1024];
        Arrays.fill(bytes, (byte) 'x');
        return Buffer.buffer(bytes);
    }
}
