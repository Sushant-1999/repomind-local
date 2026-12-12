package main

import (
	"bytes"
	"encoding/binary"
	"testing"
)

func TestParse(t *testing.T) {
	parts := analyze("package demo\n// Launch now\nfunc Launch(){ bus.Send(\"jobs.ready\") }")
	if len(parts) != 1 || parts[0].Name != "Launch" || parts[0].Start != 2 ||
		parts[0].End != 3 || parts[0].Calls[0] != "Send" || parts[0].Keys[0] != "jobs.ready" {
		t.Fatal(parts)
	}
	if analyze("not Go") != nil {
		t.Fatal("expected fallback")
	}
}
func TestRank(t *testing.T) {
	b := &bytes.Buffer{}
	for _, v := range []any{uint32(2), []float32{1, 0}, int64(8), []float32{0, 1}, int64(9), []float32{1, 0}} {
		if e := binary.Write(b, binary.LittleEndian, v); e != nil {
			t.Fatal(e)
		}
	}
	ids, err := rank(b)
	if err != nil || len(ids) != 2 || ids[0] != 9 {
		t.Fatal(ids, err)
	}
}

func TestQualifiedFacts(t *testing.T) {
	parts := analyze(`package bakery
import "net/http"
type Worker[T any] struct{}
//line fake.go:999
func (w *Worker[T]) Run(){
    bus.Publish("bread.ready", 1)
    http.HandleFunc("/orders", handler)
    os.Getenv("REGION")
    Decode[A,B]()
}`)
	if len(parts) != 3 {
		t.Fatal(parts)
	}
	want := map[fact]bool{
		{"imports", "net/http", 2}:         true,
		{"symbol", "bakery.Worker.Run", 5}: true,
		{"produces", "bread.ready", 6}:     true,
		{"selector", "bus.Publish", 6}:     true,
		{"serves", "/orders", 7}:           true,
		{"config", "REGION", 8}:            true,
		{"calls", "Decode", 9}:             true,
	}
	for _, p := range parts {
		for _, f := range p.Facts {
			delete(want, f)
		}
	}
	if len(want) > 0 {
		t.Fatal(want)
	}
}

func TestRankTies(t *testing.T) {
	b := new(bytes.Buffer)
	binary.Write(b, binary.LittleEndian, uint32(1))
	binary.Write(b, binary.LittleEndian, float32(1))
	for i := 100; i > 0; i-- {
		binary.Write(b, binary.LittleEndian, int64(i))
		binary.Write(b, binary.LittleEndian, float32(1))
	}
	ids, err := rank(b)
	if err != nil || len(ids) != 64 || ids[0] != 1 || ids[63] != 64 {
		t.Fatal(ids, err)
	}
}
