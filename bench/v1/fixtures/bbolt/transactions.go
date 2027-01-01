// Build with go build -mod=readonly from the pinned bbolt checkout.
// Run only inside a fresh directory. The parent kills a blocked child.
package main

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"strconv"

	bolt "go.etcd.io/bbolt"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func update(tx *bolt.Tx, state string) {
	b, err := tx.CreateBucketIfNotExists([]byte("records"))
	must(err)
	must(b.Put([]byte("state"), []byte(state)))
	must(b.Put([]byte("payload"), bytes.Repeat([]byte(state), 4096)))
	if state == "old" {
		nested, err := b.CreateBucket([]byte("archived"))
		must(err)
		must(nested.Put([]byte("value"), []byte("visible")))
		must(b.Put([]byte{0, 255}, []byte("binary")))
	} else {
		must(b.DeleteBucket([]byte("archived")))
		must(b.Delete([]byte{0, 255}))
		must(b.Put([]byte("pending"), []byte(state)))
	}
}

func snapshot(db *bolt.DB) {
	must(db.Update(func(tx *bolt.Tx) error { update(tx, "old"); return nil }))
	drop := errors.New("rollback")
	if db.Update(func(tx *bolt.Tx) error { update(tx, "rollback"); return drop }) != drop {
		panic("managed transaction failed to roll back")
	}
	tx, err := db.Begin(true)
	must(err)
	update(tx, "rollback")
	must(tx.Rollback())
	reader, err := db.Begin(false)
	must(err)
	// A separate writer commits while the reader holds its original view.
	done := make(chan error, 1)
	go func() {
		done <- db.Update(func(tx *bolt.Tx) error { update(tx, "new"); return nil })
	}()
	must(<-done)
	must(reader.CopyFile("old.db", 0600))
	must(reader.Rollback())
}

// Alternate bucket deletion and recreation. Copy physical bytes between
// completed writes. Tx.CopyFile synthesizes a fresh pair of meta pages,
// whereas this test checks the two different committed generations.
func generations(db *bolt.DB) {
	for i := 2; i <= 11; i++ {
		must(db.Update(func(tx *bolt.Tx) error {
			if tx.ID() != i {
				panic("unexpected transaction id")
			}
			state := "new"
			if i%2 == 0 {
				state = "old"
			}
			update(tx, state)
			b := tx.Bucket([]byte("records"))
			if state == "old" {
				must(b.Delete([]byte("pending")))
			}
			return b.Put([]byte("state"), []byte(strconv.Itoa(i)))
		}))
		data, err := os.ReadFile(db.Path())
		must(err)
		must(os.WriteFile(fmt.Sprintf("tx-%d.db", i), data, 0600))
	}
}

func main() {
	size, err := strconv.Atoi(os.Args[1])
	must(err)
	mode := os.Args[2]
	db, err := bolt.Open(mode+".db", 0600, &bolt.Options{PageSize: size, InitialMmapSize: 2 << 20})
	must(err)
	if mode == "generations" {
		generations(db)
		must(db.Close())
		return
	}
	if mode == "snapshot" {
		snapshot(db)
		must(db.Close())
		return
	}
	must(db.Update(func(tx *bolt.Tx) error { update(tx, "old"); return nil }))
	writer, err := db.Begin(true)
	must(err)
	update(writer, "new")
	switch mode {
	case "after":
		must(writer.Commit())
	case "before":
		// Stop with dirty application state and no commit.
	default:
		panic("unknown mode")
	}
	fmt.Println("ready", mode)
	var buf [1]byte
	_, err = os.Stdin.Read(buf[:])
	panic(fmt.Sprintf("lost parent: %v", err))
}
