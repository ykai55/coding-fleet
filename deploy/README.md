# Fleet FRP ingress

`https://fleet.lllw.cc` reaches the Gateway through the existing frps service on
`rp.lllw.cc`. Public nginx terminates TLS and routes the Fleet hostname to
`172.17.0.1:7041`. The client uses WSS on port 443 and connects to `gateway:8080`
over the Compose control network.

## Client

Store the existing frps token in `.env.frp-token` at the repository root, with
mode `600`. This file is ignored by Git. The file owner must match `FRPC_UID`
and `FRPC_GID` (both default to `1000`).

Include the FRP override alongside the deployment's storage override:

```bash
docker compose -f compose.yaml -f compose.dev.yaml -f compose.frp.yaml up -d
docker compose -f compose.yaml -f compose.dev.yaml -f compose.frp.yaml logs --tail 20 frpc
```

For XFS deployments, replace `compose.dev.yaml` with `compose.xfs.yaml`.
The client restarts automatically with Docker. Changes to its bind-mounted
configuration require restarting the `frpc` service.

## Public nginx

`frp-map.conf` records the deployed hostname map at
`/home/admin/docker/nginx/data/conf.d/frp-map.conf` on `rp.lllw.cc`.
Preserve any additional routes when updating this shared file. The wildcard
server in `rproxy.conf` uses `proxy_pass http://$dev_tunnel_upstream`, preserves
Host and WebSocket upgrade headers, and has one-day proxy timeouts. Gateway
streams send `X-Accel-Buffering: no` to disable nginx response buffering.

Back up the map before editing, then validate and reload:

```bash
docker exec nginx nginx -t
docker exec nginx nginx -s reload
```

Verify the public endpoint:

```bash
curl --fail https://fleet.lllw.cc/fleet/health
```

To remove the ingress, stop the Compose `frpc` service and remove the exact
`fleet.lllw.cc` entry from the public nginx map, then validate and reload nginx.
