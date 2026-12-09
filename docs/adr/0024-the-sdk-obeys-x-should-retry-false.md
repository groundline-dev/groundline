# The SDK doesn't retry an answer that says `X-Should-Retry: false`

An evaluation that hits a setup error, such as a missing Anthropic API key, answered 503 like a passing outage, so the SDK retried a request that couldn't succeed (ADR 0021). The API now adds `X-Should-Retry: false` to those answers, and the SDK doesn't retry any answer that carries it, because the status keeps its meaning and the `detail` text can be reworded without changing what the SDK does. For the same reason the SDK's errors say whether the header was there (`should_retry_forbidden`), so that callers don't have to match the text either.

## Considered Options

- Answer 500 for a setup error, which the SDK already doesn't retry: it needs no SDK change, but 500 means a bug in groundline.
- Have the SDK match the `detail` text: no API change, but rewording a message could bring the retries back.

## Consequences

- This narrows ADR 0021. A 503 without the header, including one from a proxy, is retried as before.
- `X-Should-Retry` isn't a standard header (the Anthropic SDK uses the same name), so a caller without the SDK has to learn it from the API docs.
