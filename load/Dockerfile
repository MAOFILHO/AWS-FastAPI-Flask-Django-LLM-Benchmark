# k6 with the xk6-sse extension, so streamed responses can be timed token by token.
FROM golang:1-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
RUN apk add --no-cache git && go install go.k6.io/xk6@v1.5.3
# xk6-sse v0.2.0 (commit 6f12f6a) hands the setup callback a pointer to a pointer, which the
# JavaScript runtime in k6 v2.4.0 does not unwrap, so `client.on` is missing. Pass the pointer.
RUN git clone -q https://github.com/phymbert/xk6-sse /xk6-sse \
 && git -C /xk6-sse checkout -q 6f12f6a6cd8cd7e0f6d1797dc31880ad89561284 \
 && sed -i 's/rt.ToValue(&client))/rt.ToValue(client))/' /xk6-sse/sse.go \
 && grep -q 'setupFn(sobek.Undefined(), rt.ToValue(client))' /xk6-sse/sse.go
RUN CGO_ENABLED=0 xk6 build v2.4.0 --with github.com/phymbert/xk6-sse=/xk6-sse --output /k6
FROM grafana/k6:2.4.0@sha256:d41bb79cd8de5a7ad619b53570e3712633e8bff0937010a5c6c57a4747e7a276
COPY --from=build /k6 /usr/bin/k6
