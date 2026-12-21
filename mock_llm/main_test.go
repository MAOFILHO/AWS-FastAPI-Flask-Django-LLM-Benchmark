package main

import (
	"bufio"
	"net/http"
	"net/http/httptest"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestDelaysAreSeededAndMatchTheDistribution(t *testing.T) {
	d := delays{800, 6000, 15000}
	if d.forSeed("a") != d.forSeed("a") || d.forSeed("a") == d.forSeed("b") {
		t.Fatal("delay must depend on the seed and nothing else")
	}
	const n = 100000
	v := make([]float64, n)
	for i := range v {
		v[i] = d.forSeed("measure-1-" + strconv.Itoa(i))
	}
	sort.Float64s(v)
	for _, c := range []struct{ q, want float64 }{{.5, 800}, {.99, 6000}} {
		if got := v[int(c.q*n)]; got < c.want*.95 || got > c.want*1.05 {
			t.Errorf("q%v = %v, want about %v", c.q, got, c.want)
		}
	}
	if v[n-1] > 15000 {
		t.Errorf("cap exceeded: %v", v[n-1])
	}
}

func TestZeroMedianMeansNoDelay(t *testing.T) {
	if got := (delays{0, 0, 15000}).forSeed("a"); got != 0 {
		t.Fatal(got)
	}
}

func TestStreamSendsTokensAfterTheSeededDelay(t *testing.T) {
	d := delays{100, 100, 15000} // sigma 0: every request waits exactly 100 ms
	srv := httptest.NewServer(handler(d, stream{tokens: 5, interval: 20 * time.Millisecond}))
	defer srv.Close()
	req, _ := http.NewRequest("POST", srv.URL+"/v1/completions", strings.NewReader(`{"prompt":"hi","stream":true}`))
	req.Header.Set("X-Request-Id", "s")
	start := time.Now()
	res, err := http.DefaultClient.Do(req)
	if err != nil || res.StatusCode != 200 || res.Header.Get("Content-Type") != "text/event-stream" {
		t.Fatalf("bad response: %v %v", res, err)
	}
	if time.Since(start) > 50*time.Millisecond {
		t.Error("headers must arrive before the first token")
	}
	var events []string
	var firstAt time.Duration
	scanner := bufio.NewScanner(res.Body)
	for scanner.Scan() {
		if data, ok := strings.CutPrefix(scanner.Text(), "data: "); ok {
			if events == nil {
				firstAt = time.Since(start)
			}
			events = append(events, data)
		}
	}
	if firstAt < 100*time.Millisecond || firstAt > 150*time.Millisecond {
		t.Errorf("first token at %v, want about 100ms", firstAt)
	}
	if total := time.Since(start); total < 180*time.Millisecond {
		t.Errorf("stream took %v, want at least 180ms", total)
	}
	want := []string{`{"token":"This "}`, `{"token":"is "}`, `{"token":"a "}`, `{"token":"canned "}`, `{"token":"answer "}`, `{"delay_ms":100,"done":true}`}
	if strings.Join(events, "|") != strings.Join(want, "|") {
		t.Errorf("events = %v", events)
	}
}
