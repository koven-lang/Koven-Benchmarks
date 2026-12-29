//go:build ignore

// With Go 1.27.3 run go run gen_printable.go >src/runes/printable.ko.
// Use the same definition of printable as Go's quoted string diagnostics.
package main

import (
	"fmt"
	"strconv"
	"unicode"
)

func main() {
	fmt.Println("package runes")
	fmt.Println("// Go Unicode", unicode.Version, "from gen_printable.go. Inclusive low, high pairs for strconv.IsPrint.")
	fmt.Println("public fun printableRanges(): Array<Int> = arrayOf(")
	fmt.Print("    ")
	n := 0
	for c := rune(0); c <= unicode.MaxRune; c++ {
		if !strconv.IsPrint(c) {
			continue
		}
		start := c
		for strconv.IsPrint(c + 1) {
			c++
		}
		if n > 0 {
			if n%6 == 0 {
				fmt.Print(",\n    ")
			} else {
				fmt.Print(", ")
			}
		}
		fmt.Printf("%d, %d", start, c)
		n++
	}
	fmt.Println("\n)")
}
