# The SDK uses HTTP only for this machine, with an opt-in, and follows no redirects

Every call sends the API key, and we want trying the app locally to be easy while sending a key unencrypted stays a deliberate choice. The SDK accepts `https://` for any host, and `http://` only for `localhost`, `127.0.0.1` or `[::1]` with `allow_insecure_http=True`, and those local HTTP requests skip proxies set in the environment or system settings. It follows no redirect and raises an error that says the answer was one, so the key only goes to the address the developer wrote.

## Considered Options

- HTTPS only: safest, but it gets in the way of trying the app locally.
- Local HTTP without the opt-in, or an environment variable for it: easier, but a key could travel unencrypted without anyone seeing that choice in the code.
- Follow redirects on the same host: saves fixing a URL, but adds rules about where the key may be sent.

## Consequences

- A deployment on another machine needs HTTPS, even a test deployment. AWS test deployments already use only HTTPS (ADR 0015).
- An app in a container can't reach an HTTP server on its host through `host.docker.internal`.
- Port forwarding can make `localhost` reach a remote machine, so use a separate key for local servers.
