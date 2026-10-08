FROM golang:1.27-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY cmd ./cmd
COPY internal ./internal
RUN CGO_ENABLED=0 go build -trimpath -o /relay ./cmd/relay
FROM alpine:3.23
RUN adduser -D -u 10001 relay
USER relay
COPY --from=build /relay /usr/local/bin/relay
EXPOSE 8080
HEALTHCHECK --interval=2s --timeout=2s --start-period=5s --retries=20 CMD wget -q -O /dev/null http://localhost:8080/readyz || exit 1
ENTRYPOINT ["relay"]
