// Mock LLM: returns canned output after a seeded, log-normally distributed delay.
// With "stream": true it sends the answer as server-sent events instead: the delay
// becomes the time to first token, then tokens follow at a fixed interval.
package main

import (
	"encoding/json"
	"hash/fnv"
	"log"
	"math"
	"math/rand/v2"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

const answer = "This is a canned answer from the mock model."

const z99 = 2.3263478740408408 // 99th percentile of the standard normal

type delays struct{ medianMs, p99Ms, capMs float64 }

type stream struct {
	tokens   int
	interval time.Duration
}

// forSeed always gives the same delay for the same seed, so every Variant
// faces the same sequence.
func (d delays) forSeed(seed string) float64 {
	if d.medianMs <= 0 {
		return 0
	}
	h := fnv.New64a()
	h.Write([]byte(seed))
	z := rand.New(rand.NewPCG(h.Sum64(), 0)).NormFloat64()
	sigma := math.Log(d.p99Ms/d.medianMs) / z99
	ms := d.medianMs * math.Exp(sigma*z)
	return math.Round(math.Min(ms, d.capMs)*1000) / 1000
}

func envFloat(name string, fallback float64) float64 {
	s := os.Getenv(name)
	if s == "" {
		return fallback
	}
	v, err := strconv.ParseFloat(s, 64)
	if err != nil {
		log.Fatalf("%s: %v", name, err)
	}
	return v
}

func handler(d delays, st stream) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte("ok"))
	})
	mux.HandleFunc("POST /v1/completions", func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		var body struct {
			Prompt string `json:"prompt"`
			Stream bool   `json:"stream"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil || body.Prompt == "" {
			http.Error(w, "bad request", http.StatusBadRequest)
			return
		}
		seed := r.Header.Get("X-Request-Id")
		if seed == "mock-fail" {
			http.Error(w, "injected failure", http.StatusInternalServerError)
			return
		}
		ms := d.forSeed(seed)
		wait := func(until time.Duration) bool {
			select {
			case <-time.After(until - time.Since(start)):
				return true
			case <-r.Context().Done():
				return false
			}
		}
		firstToken := time.Duration(ms * float64(time.Millisecond))
		if !body.Stream {
			if !wait(firstToken) {
				return
			}
			w.Header().Set("Content-Type", "application/json")
			json.NewEncoder(w).Encode(map[string]any{"text": answer, "delay_ms": ms})
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		w.Header().Set("Cache-Control", "no-cache")
		w.WriteHeader(http.StatusOK)
		flush := w.(http.Flusher).Flush
		flush()
		words := strings.SplitAfter(answer, " ")
		for i := range st.tokens {
			if !wait(firstToken + time.Duration(i)*st.interval) {
				return
			}
			event, _ := json.Marshal(map[string]string{"token": words[i%len(words)]})
			w.Write([]byte("data: " + string(event) + "\n\n"))
			flush()
		}
		event, _ := json.Marshal(map[string]any{"done": true, "delay_ms": ms})
		w.Write([]byte("data: " + string(event) + "\n\n"))
		flush()
	})
	return mux
}

func main() {
	d := delays{envFloat("DELAY_MEDIAN_MS", 800), envFloat("DELAY_P99_MS", 6000), envFloat("DELAY_CAP_MS", 15000)}
	st := stream{int(envFloat("STREAM_TOKENS", 50)), time.Duration(envFloat("TOKEN_INTERVAL_MS", 20) * float64(time.Millisecond))}
	log.Printf("mock LLM on :9000 %+v %+v", d, st)
	log.Fatal(http.ListenAndServe(":9000", handler(d, st)))
}
