package bench;

import io.smallrye.mutiny.Uni;
import io.vertx.core.Context;
import io.vertx.core.Vertx;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.core.HttpHeaders;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;
import org.eclipse.microprofile.config.inject.ConfigProperty;

import java.util.Arrays;

@Path("/rest")
@Produces(MediaType.APPLICATION_OCTET_STREAM)
public class BenchResource {
    private static final byte[] PAYLOAD = new byte[1024];

    static {
        Arrays.fill(PAYLOAD, (byte) 'x');
    }

    @ConfigProperty(name = "bench.expect-virtual", defaultValue = "false")
    boolean expectVirtual;

    @GET
    @Path("/fast")
    public Response fast() {
        return respond();
    }

    @GET
    @Path("/wait20")
    public Response wait20() throws InterruptedException {
        Thread.sleep(20);
        return respond();
    }

    @GET
    @Path("/fast-uni")
    public Uni<Response> fastUni() {
        return Uni.createFrom().item(reactiveResponse());
    }

    @GET
    @Path("/wait20-uni")
    public Uni<Response> waitUni() {
        if (!Context.isOnEventLoopThread()) {
            return Uni.createFrom().item(unexpectedThread());
        }
        return Uni.createFrom().emitter(emitter ->
            Vertx.currentContext().owner().setTimer(20, ignored -> emitter.complete(reactiveResponse())));
    }

    private Response reactiveResponse() {
        return Context.isOnEventLoopThread() ? payload() : unexpectedThread();
    }

    private Response respond() {
        boolean virtual = Thread.currentThread().isVirtual();
        if (virtual != expectVirtual || Context.isOnEventLoopThread()) {
            return unexpectedThread();
        }
        return payload();
    }

    private static Response unexpectedThread() {
        return Response.serverError().entity("Unexpected REST handler thread").build();
    }

    private static Response payload() {
        return Response.ok(PAYLOAD)
            .header(HttpHeaders.CONTENT_LENGTH, PAYLOAD.length)
            .build();
    }
}
