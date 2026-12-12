package main

import (
    "bytes"
    "encoding/binary"
    "testing"
)

func TestParse(t *testing.T) {
    parts := analyze("package demo\n// Launch now\nfunc Launch(){ bus.Send(\"jobs.ready\") }")
    if len(parts)!=1 || parts[0].Name!="Launch" || parts[0].Start!=2 ||
        parts[0].End!=3 || parts[0].Calls[0]!="Send" || parts[0].Keys[0]!="jobs.ready" {
        t.Fatal(parts)
    }
    if analyze("not Go")!=nil { t.Fatal("expected fallback") }
}
func TestRank(t *testing.T) {
    b := &bytes.Buffer{}
    for _, v := range []any{uint32(2), []float32{1,0}, int64(8), []float32{0,1}, int64(9), []float32{1,0}} {
        if e := binary.Write(b, binary.LittleEndian, v); e!=nil { t.Fatal(e) }
    }
    ids, err := rank(b)
    if err!=nil || len(ids)!=2 || ids[0]!=9 { t.Fatal(ids, err) }
}
