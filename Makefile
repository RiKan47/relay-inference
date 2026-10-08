.PHONY: build test integration db-up run
build:
	go build -o bin/relay ./cmd/relay
test:
	go test -race ./...
integration:
	TEST_DATABASE_URL=postgres://relay:relay-local@localhost:55432/relay?sslmode=disable go test -race -count=1 ./...
db-up:
	docker compose up -d --wait postgres
run:
	go run ./cmd/relay
