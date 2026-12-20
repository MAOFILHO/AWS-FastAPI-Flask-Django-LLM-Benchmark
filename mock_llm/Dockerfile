FROM golang:1-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
WORKDIR /src
COPY go.mod *.go ./
RUN go test ./... && CGO_ENABLED=0 go build -o /mockllm .
FROM scratch
COPY --from=build /mockllm /mockllm
ENTRYPOINT ["/mockllm"]
