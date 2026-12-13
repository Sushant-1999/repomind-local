// Local helpers. No source files are opened by this program.
package main

import (
	"bufio"
	"container/heap"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"io"
	"os"
	"strconv"
	"strings"
)

type part struct {
	Start    int
	End      int
	Name     string
	Calls    []string
	Keys     []string
	Facts    []fact
	Bindings []binding `json:",omitempty"`
}

// A literal and named last argument of one registration expression.
// Only used on checked files while preparing an answer.
type binding struct {
	Method, Path, Handler string
	Start, End            int
}

type fact struct {
	Kind string
	Term string
	Line int
}

// Qualified names are syntactic. Receiver and import aliases need no type loading.
func exprName(expr ast.Expr) string {
	switch e := expr.(type) {
	case *ast.Ident:
		return e.Name
	case *ast.SelectorExpr:
		if prefix := exprName(e.X); prefix != "" {
			return prefix + "." + e.Sel.Name
		}
		return e.Sel.Name
	case *ast.StarExpr:
		return exprName(e.X)
	case *ast.ParenExpr:
		return exprName(e.X)
	case *ast.IndexExpr:
		return exprName(e.X)
	case *ast.IndexListExpr:
		return exprName(e.X)
	}
	return ""
}

func literal(e ast.Expr) string {
	if l, ok := e.(*ast.BasicLit); ok && l.Kind == token.STRING {
		if v, err := strconv.Unquote(l.Value); err == nil && len(v) <= 160 {
			return v
		}
	}
	return ""
}

func analyze(src string) []part {
	return analyzeMode(src, false)
}

func analyzeMode(src string, diagram bool) []part {
	fs := token.NewFileSet()
	file, err := parser.ParseFile(fs, "input.go", src, parser.ParseComments|parser.SkipObjectResolution)
	if err != nil {
		return nil
	}
	parts := []part{}
	line := func(p token.Pos) int { return fs.PositionFor(p, false).Line }
	for _, decl := range file.Decls {
		p := part{Start: line(decl.Pos()), End: line(decl.End())}
		add := func(kind, term string, pos token.Pos) {
			if term != "" && len(term) <= 256 {
				p.Facts = append(p.Facts, fact{kind, term, line(pos)})
			}
		}
		switch d := decl.(type) {
		case *ast.FuncDecl:
			p.Name = d.Name.Name
			prefix := file.Name.Name
			if d.Recv != nil && len(d.Recv.List) > 0 {
				prefix += "." + exprName(d.Recv.List[0].Type)
			}
			add("symbol", prefix+"."+p.Name, d.Name.Pos())
			if d.Doc != nil {
				p.Start = line(d.Doc.Pos())
			}
		case *ast.GenDecl:
			if d.Doc != nil {
				p.Start = line(d.Doc.Pos())
			}
			for _, spec := range d.Specs {
				switch s := spec.(type) {
				case *ast.TypeSpec:
					add("symbol", file.Name.Name+"."+s.Name.Name, s.Pos())
				case *ast.ValueSpec:
					for _, name := range s.Names {
						add("symbol", file.Name.Name+"."+name.Name, name.Pos())
					}
				case *ast.ImportSpec:
					add("imports", literal(s.Path), s.Pos())
				}
			}
			if len(d.Specs) > 0 {
				switch spec := d.Specs[0].(type) {
				case *ast.TypeSpec:
					p.Name = spec.Name.Name
				case *ast.ValueSpec:
					if len(spec.Names) > 0 {
						p.Name = spec.Names[0].Name
					}
				}
			}
		}
		ast.Inspect(decl, func(n ast.Node) bool {
			switch x := n.(type) {
			case *ast.IfStmt, *ast.SwitchStmt, *ast.TypeSwitchStmt, *ast.SelectStmt, *ast.RangeStmt, *ast.ForStmt:
				if diagram {
					add("branch", "condition", x.Pos())
				}
			case *ast.ReturnStmt:
				if diagram {
					add("return", "return", x.Pos())
				}
			case *ast.CallExpr:
				full := exprName(x.Fun)
				name := full[strings.LastIndex(full, ".")+1:]
				if name == "" {
					return true
				}
				p.Calls = append(p.Calls, name)
				add("calls", name, x.Pos())
				if diagram {
					add("invoke", full, x.Pos())
				}
				if full != name {
					add("selector", full, x.Pos())
				}
				if len(x.Args) == 0 {
					return true
				}
				arg := literal(x.Args[0])
				pos := x.Args[0].Pos()
				if diagram && arg != "" && len(x.Args) >= 2 {
					switch strings.ToLower(name) {
					case "handle", "handlefunc", "route", "get", "post", "put", "delete", "patch", "listen", "subscribe", "consume", "on":
						last := x.Args[len(x.Args)-1]
						handler := exprName(last)
						add("argument", handler, last.Pos())
						if handler != "" && len(handler) <= 160 && strings.HasPrefix(arg, "/") {
							p.Bindings = append(p.Bindings, binding{name, arg, handler, line(x.Pos()), line(x.End())})
						}
					}
				}
				switch strings.ToLower(name) {
				case "send", "publish", "produce", "emit":
					add("produces", arg, pos)
				case "listen", "subscribe", "consume", "on":
					add("consumes", arg, pos)
				case "handle", "handlefunc", "route":
					add("serves", arg, pos)
				case "get", "post", "put", "delete", "patch":
					if strings.HasPrefix(arg, "/") {
						if len(x.Args) > 1 {
							add("serves", arg, pos)
						} else {
							add("requests", arg, pos)
						}
					}
				case "newrequest", "newrequestwithcontext":
					i := 1
					if name == "NewRequestWithContext" {
						i = 2
					}
					if len(x.Args) > i {
						add("requests", literal(x.Args[i]), x.Args[i].Pos())
					}
				case "getenv", "lookupenv":
					add("config", arg, pos)
				case "setenv":
					add("sets", arg, pos)
				}
			case *ast.BasicLit:
				if x.Kind == token.STRING {
					if s, e := strconv.Unquote(x.Value); e == nil && len(s) <= 160 {
						p.Keys = append(p.Keys, s)
					}
				}
			}
			return true
		})
		parts = append(parts, p)
	}
	return parts
}

type hit struct {
	ID    int64
	Score float64
}
type best []hit

func (b best) Len() int { return len(b) }
func (b best) Less(i, j int) bool {
	if b[i].Score == b[j].Score {
		return b[i].ID > b[j].ID
	}
	return b[i].Score < b[j].Score
}
func (b best) Swap(i, j int) { b[i], b[j] = b[j], b[i] }
func (b *best) Push(x any)   { *b = append(*b, x.(hit)) }
func (b *best) Pop() any {
	old := *b
	n := len(old) - 1
	*b = old[:n]
	return old[n]
}

// Wire format: uint32 dimension, query vector, then (int64 ID, vector) records.
// Float32s are little endian. Keep only the 64 highest dot products.
func rank(r io.Reader) ([]int64, error) {
	read := func(dst any) error { return binary.Read(r, binary.LittleEndian, dst) }
	var dim uint32
	if err := read(&dim); err != nil || dim == 0 || dim > 65536 {
		return nil, fmt.Errorf("invalid dimension")
	}
	q, v := make([]float32, dim), make([]float32, dim)
	if err := read(q); err != nil {
		return nil, err
	}
	b := &best{}
	for {
		var id int64
		if err := read(&id); err != nil {
			if err == io.EOF {
				break
			}
			return nil, err
		}
		if err := read(v); err != nil {
			return nil, err
		}
		var score float64
		for i, x := range q {
			score += float64(x) * float64(v[i])
		}
		if b.Len() < 64 {
			heap.Push(b, hit{id, score})
		} else if score > (*b)[0].Score || (score == (*b)[0].Score && id < (*b)[0].ID) {
			(*b)[0] = hit{id, score}
			heap.Fix(b, 0)
		}
	}
	out := make([]int64, b.Len())
	for i := len(out) - 1; i >= 0; i-- {
		out[i] = heap.Pop(b).(hit).ID
	}
	return out, nil
}

func main() {
	r, enc := bufio.NewReaderSize(os.Stdin, 65536), json.NewEncoder(os.Stdout)
	if len(os.Args) == 2 && os.Args[1] == "rank" {
		ids, err := rank(r)
		if err != nil || enc.Encode(ids) != nil {
			os.Exit(1)
		}
		return
	}
	dec := json.NewDecoder(r)
	for {
		var src string
		if err := dec.Decode(&src); err != nil {
			if err == io.EOF {
				return
			}
			os.Exit(1)
		}
		if enc.Encode(analyzeMode(src, len(os.Args) == 2 && os.Args[1] == "diagram")) != nil {
			os.Exit(1)
		}
	}
}
