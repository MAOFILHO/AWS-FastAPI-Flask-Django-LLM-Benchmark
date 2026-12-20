package main

import (
	"sort"
	"strconv"
	"testing"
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
