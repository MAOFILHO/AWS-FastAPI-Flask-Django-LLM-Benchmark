// Mock LLM: returns canned output after a seeded, log-normally distributed delay.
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
	"time"
)

const z99 = 2.3263478740408408 // 99th percentile of the standard normal

type delays struct{ medianMs, p99Ms, capMs float64 }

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

func handler(d delays) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte("ok"))
	})
	mux.HandleFunc("POST /v1/completions", func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		var body struct {
			Prompt string `json:"prompt"`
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
		select {
		case <-time.After(time.Duration(ms*float64(time.Millisecond)) - time.Since(start)):
		case <-r.Context().Done():
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"text":     "This is a canned answer from the mock model.",
			"delay_ms": ms,
		})
	})
	return mux
}

func main() {
	d := delays{envFloat("DELAY_MEDIAN_MS", 800), envFloat("DELAY_P99_MS", 6000), envFloat("DELAY_CAP_MS", 15000)}
	log.Printf("mock LLM on :9000 %+v", d)
	log.Fatal(http.ListenAndServe(":9000", handler(d)))
}
