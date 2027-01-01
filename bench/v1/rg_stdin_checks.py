"""Compare inherited stdin, read-ahead and early exits with the ripgrep CLI."""
from itertools import permutations
import gzip
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile


def file_cases():
    data = b'hit pre\nother\nhit one\nhit two\n'
    for args in ('hit', 'hit -', '-nb hit', '-nb hit -', '-m0 hit -', '-q hit -',
                 '-m1 hit -', '-m2 hit', '-v hit', '-l hit -', 'hit - -',
                 '-e hit - -', '-f - -', '-f - -f - sample', '--files - -'):
        yield args, data, 8
    for args in ('-f - sample', '--in - -e hit', '--in - hit', '--in - hit -',
                 '--in - --in - hit', '--in - --in0 - hit', '-f - --in -'):
        yield args, b'other\nsample\n', 6
    for args in ('-q hit -', '-m1 hit -', '-m2 hit -', '-l hit -', '-m0 hit -'):
        yield args, b'pre\nhit\n' + b'other\n'*1800 + b'hit\n', 4
    # The line containing the first match straddles the initial 8 KiB
    # read or lands in the following buffer. Context retains a prior line.
    for k in (8188, 8192):
        for args in ('-m1 hit -', '-q hit -', '-m1 -B1 hit -', '-m1 -E utf-8 hit -'):
            yield args, b'a'*k + b'\nhit\n' + b'other\n'*12000, 0
    # With binary detection, a NUL becomes a record boundary before
    # matching. A dot must not bridge it and hide a later valid match.
    binary = b'a\0b\n' + b'a'*8200 + b'\naxb\n'
    for flags in ('-q', '-m1', '-l', '-m1 -c', '--files-without-match', '--text -m1',
                  '--null-data -q', '-m1 -E utf-8', '--no-unicode -m1'):
        yield flags + ' a.b -', binary, 0
    for args in ('-m1 ^a$ -', '-q ^b$ -', '-m1 -v a -', '-m1 -c ^a$ -',
                 '-m2 ^b$ -', '-m1 -A1 ^b$ -', '--text -q ^b$ -', '--null-data -m1 ^a$ -'):
        yield args, binary, 0
    # The summary printer uses the record delimiter for counts and
    # file names. Suppressed binary context may stop before a match.
    for args in ('-l --null-data ^a$ -', '--files-without-match --null-data ^b$ -',
                 '-m1 -c --null-data ^a$ -', '-m1 -cH0 --null-data ^a$ -',
                 '-m1 -B1 ^b$ -', '-m1 -B1 ^a$ -', '-m1 -B1 a.b -',
                 '-m1 -B1 -q ^b$ -', '-m1 -B1 -c ^b$ -', '-m1 -B1 -l ^b$ -'):
        yield args, binary, 0
    # A match inside the final context window counts but cannot extend
    # the window. Check both the reported matches and the read position.
    for flags in ('-m2 -A2 -c', '-m2 -C2 --count-matches', '-m2 -A2 -n',
                  '-m2 -A2 -c --passthru', '-m2 -A2 -c --stop-on-nonmatch'):
        yield flags + ' x -', b'x\nx\ny\nxx\nx\n' + b'q'*8200, 0
    yield '-m2 -A2 -c ^x$ -', b'x\nq\0x\nq\nx\nx\n', 0
    # Stop after presenting the first unselected row, even when -m
    # shadowed another hit. It is context, never an extra match.
    for flags in ('-m1 -A1 -n', '-m1 -C3 -on', '-m1 -A2 --count-matches',
                  '-m1 --passthru -n', '-m3 -A2 -n', '-A2 -n', '-c'):
        yield '--stop-on-nonmatch ' + flags + ' x -', b'pre\nx\nxx\ny\nx\n' + b'q'*8200, 4
    yield '--stop-on-nonmatch --null-data -A2 -n x -', b'x\0y\0x\0' + b'q'*8200, 0
    yield '--stop-on-nonmatch --crlf -m1 -A1 -n x -', b'x\r\nx\r\nx\r\n', 0
    # Inverted searches can scan an entire group before switching to
    # single records. Do not stop their read-ahead at the first gap.
    yield '--stop-on-nonmatch -m1 -A3 -vc x -', b'x\nx\nq\nx\n' + b'z'*10000, 0
    # The standard printer stops at a binary match, before delivering
    # another context row. Check search offsets as well as read-ahead.
    for path in ('input', '-'):
        for flags in ('-m1 -A1', '-m2', '--passthru', '-c', '-l', '-q',
                      '--count-matches', '--files-without-match', '--text'):
            yield f'--stop-on-nonmatch --stats {flags} x {path}', b'\0x\ny\n', 0
    yield '--stop-on-nonmatch --stats -m1 -A1 x -', b'pre\n\0x\ny\n' + b'z'*9000, 4
    yield '--stop-on-nonmatch --stats -n x -', b'pre\nxx\nx\n\0y\n', 4
    # An explicit file also delivers the first three bytes before a
    # later NUL. A stripped BOM consumes this probe by itself.
    for flags in ('-m1', '-m1 -A1', '--passthru'):
        for bom in (b'', b'\xef\xbb\xbf'):
            yield f'--stop-on-nonmatch --stats {flags} x input', bom + b'xx\nx\n\0y\n', 0
    # A previously printed passthru row does not imply that the
    # first binary match has already been counted.
    for path in ('input', '-'):
        yield f'--stop-on-nonmatch --passthru x {path}', b'yy\nx\ny\n\0', 0
    # The fast inverted search first finds the end of a group, but
    # the standard binary printer accepts just its first selected row.
    for path in ('input', '-'):
        yield f'--stop-on-nonmatch --passthru x {path}', b'y\nx\0', 0
        for payload in (b'x\nz\ny\0', b'x\nz\nx\ny\0', b'x\nz\ny\0tail', b'\0x\n', b'y\0x\n'):
            yield f'--stop-on-nonmatch --stats -v -n x {path}', payload, 0
        for flags in ('-m1 -A1', '--passthru', '-c'):
            yield f'--stop-on-nonmatch --stats -v {flags} x {path}', b'x\nz\ny\0', 0
    yield '--stop-on-nonmatch --stats -v -n x -', b'pre\nx\nz\ny\0' + b'z'*9000, 4
    # Binary context is offered before an inverted match. A rejected
    # context row still contributes to the searched group's byte count.
    for target in ('--no-mmap x input', 'x -'):
        for payload in (b'x\ny\0' + b'y'*8188 + b'\n', b'xxx\ny\0' + b'z\n'*4300,
                     b'xxx\ny\0' + b'y'*65535 + b'\n', b'x\ny\n' + b'x'*9000 + b'\0'):
            yield f'--stop-on-nonmatch --stats -v -B1 {target}', payload, 0
    # A positive row ends the first inverted group only inside its
    # own block. Keep the shared position and binary notice in sync.
    for flags in ('-v', '-v -A1', '-v -B1', '-v -m1'):
        for head in (b'y\nx\n', b'yyy\nx\n'):
            yield f'--stop-on-nonmatch --stats {flags} x -', head + b'x'*9000 + b'\0', 0
    yield '--stop-on-nonmatch --stats -v x -', b'y\nx\0' + b'y'*9000 + b'\n', 0
    # The next complete row in the same block still receives pending
    # after-context, without a separator. Numbering distinguishes them.
    yield '--stop-on-nonmatch --stats -v -n -A1 x -', b'yyy\nx\nxx\n', 0
    yield '--stop-on-nonmatch --stats -v -n -A1 x -', b'yyy\nx\ny\n', 0
    # Slice search detects the initial binary byte before offering
    # records. The choice is automatic only for at most ten files.
    for flags in ('--mmap', '--no-mmap', '--mmap --no-mmap', '--no-mmap --mmap',
                  '-E utf-8', '--mmap -E utf-8', '-E none', '--no-mmap -E none'):
        yield f'--stop-on-nonmatch --stats {flags} -m1 x input', b'xx\nx\n\0y\n', 0
    for count in (10, 11):
        yield '--stop-on-nonmatch --stats -m1 x ' + ' '.join(['input']*count), b'\0x\ny\n', 0
    for encoding in ('utf-8-sig', 'utf-16-le', 'utf-16-be'):
        bom = '\ufeff' if encoding.startswith('utf-16') else ''
        yield '--stop-on-nonmatch --stats --mmap -m1 x input', (bom + '\0x\ny\n').encode(encoding), 0
    # Absolute anchors force a line-at-a-time search. A line anchor
    # keeps the fast inverted group, even for the same matching row.
    for pattern in (r'\Ax', r'x\z', '(?-m)^x', '^x$'):
        yield f'--stop-on-nonmatch --stats -v -n {pattern} -', b'yyy\nx\ny\n', 0
    # After the initial binary probe, test only selected records and
    # their context. A hit beyond -m1 must not retroactively suppress output.
    yield '--stop-on-nonmatch -B1 x input', b'y'*65535+b'\n\0y\nx\n', 0
    yield '--stop-on-nonmatch -v x input', b'x'*65535+b'\n\0y\n', 0
    yield '--stop-on-nonmatch -m1 x input', b'x\nx\n'+b'z'*65536+b'\0x\n', 0
    yield '--stop-on-nonmatch -A1 x input', b'y'*65535+b'\nx\n\0y\n', 0
    yield '--stop-on-nonmatch --stats -m1 -z x input', b'xx\nx\n\0y\n', 0
    # Do not rewrite literal anchors inside a class, including a POSIX
    # sub-class or a leading literal closing bracket.
    yield '-n (?-m)[[:digit:]$] -', b'$\nz\n7\n', 0
    yield '-n (?-m)[]^] -', b'^\nA\n', 0
    yield '--stop-on-nonmatch --stats -m1 -z x input.gz', gzip.compress(b'xx\nx\n\0y\n', mtime=0), 0
    yield '--stop-on-nonmatch --stats -v -m1 x input', b'y\nx', 0
    # A skipped gap can require a separator just before a binary notice.
    for tail in (b'\0x\nx\n', b'x\n\0y\n', b'x\n\0y\nx\n'):
        yield '--stop-on-nonmatch --stats -n -v -A1 x input', b'x\n'+b'z'*65533+b'\n'+tail, 0
    # A binary inverted group cannot extend into the next decoder
    # block. A complete probe row frees space unless context retains it.
    for flags in ('', '-m1', '-A1'):
        yield f'--stop-on-nonmatch --stats -v {flags} x input', b'xxx\ny\0' + b'y'*65535 + b'\n', 0
    for head, limit, flags in ((b'xxx\ny\0', 65536, ''), (b'x\ny\0', 65538, ''),
                               (b'xx\ny\0', 65539, ''), (b'xx\ny\0', 65536, '-A1'),
                               (b'\xef\xbb\xbfxxx\ny\0', 65539, ''),
                               (b'xxx\ny\0', 8195, '-E utf-8')):
        for end in (limit, limit+1):
            payload = head + b'y'*(end-len(head)-1) + b'\n'
            yield f'--stop-on-nonmatch --stats -v -m1 {flags} x input', payload, 0
    # The decoder can deliver the initial three bytes separately
    # even when a byte limit or -z disables early stdin termination.
    for option, path in (('--max-bytes 64', '-'), ('-z', '-'), ('-z', 'input')):
        for payload in (b'y\0z\nz\n', b'\0\nx\n'):
            yield f'--stop-on-nonmatch --stats -v -m1 {option} x {path}', payload, 0
    for encoding in ('utf-16-le', 'utf-16-be'):
        for path in ('input', '-'):
            yield f'--stop-on-nonmatch --stats -v -m1 x {path}', '\ufeffy\nx\nz\0'.encode(encoding), 0
    # The initial block is taken from decompressed data, never the gzip header.
    for encoding in ('utf-8', 'utf-8-sig', 'utf-16-le', 'utf-16-be'):
        bom = '\ufeff' if encoding.startswith('utf-16') else ''
        payload = gzip.compress((bom + 'y\0z\nz\n').encode(encoding), mtime=0)
        yield '--stop-on-nonmatch --stats -v -m1 -z x input.gz', payload, 0
    for option, path in (('--max-bytes 8', '-'), ('-z', '-'), ('-z', 'input'), ('', '-')):
        yield f'--stop-on-nonmatch --stats -v -m1 -E utf8 {option} x {path}', b'\0\x80\n', 0
    # A split scalar contributes nothing to the first decoded block.
    # A preceding malformed byte already contributed a replacement.
    for lead in (b'y\0', b'\x80\0'):
        payload = lead + 'é\n'.encode()
        yield '--stop-on-nonmatch --stats -v -m1 -E utf8 x input', payload, 0
        yield '--stop-on-nonmatch --stats -v -m1 -E utf8 --max-bytes 8 x -', payload, 0
        yield '--stop-on-nonmatch --stats -v -m1 -E utf8 -z x input.gz', gzip.compress(payload, mtime=0), 0
    yield '--stop-on-nonmatch --stats -v -m1 x input', b'\xef\xbb\xbf\0\nx\n', 0
    # Synthetic separators and summary lines use CRLF. Preserve actual
    # LF input, explicit NUL output and the binary notice's final LF.
    for flags in ('-c', '-l', '-l0', '-cH0', '-H --heading', '-H0 --heading', '-B1', '-B1 --context-separator=:'):
        yield '--crlf ' + flags + ' x -', b'x\nq\nq\nx', 0
    yield '--crlf -B1 x -', b'x\n\nq\0foo\0' + b'z'*8200 + b'\nx\n', 0
    # The decoder delivers the first three bytes before the buffered
    # remainder. A NUL in the latter must not hide an earlier complete
    # match, or stop reading when a second match is still required.
    for flags in ('-m1', '-m1 -A2', '-m2', '-m2 -A2', '-m2 -B1', '-m2 -C1',
                  '-m2 -A2 -E utf-8', '-m2 -A2 -E none'):
        yield flags + ' ^x$ -', b'head\nx\nq\nqq\0' + b'z'*80000 + b'\nx\n', 5
    # Without -m the standard printer still stops on a binary match or
    # pending context. Neither an already delivered hit nor a NUL alone
    # ends the search for the next hit.
    for flags in ('', '-A1', '-A2', '-B1', '-C1'):
        yield flags + ' ^x$ -', b'x\nq\nqq\0' + b'z'*80000 + b'\nx\n', 0
        yield flags + ' ^x$ -', b'x\nq\nqq\0x\n' + b'z'*80000 + b'\nx\n', 0
    for head in (b'x\n\0', b'xx\n', b'xxx\n', b'x\n\n', b'\xef\xbb\xbfx\n'):
        yield '-m2 -A2 ^x+$ -', head + b'qq\0', 0
    yield '-m1 -A1 ^x$ -', b'x\n\nqq\0', 0
    # A stripped BOM occupies three input bytes but no line-buffer space.
    for flags in ('', '-m2 -A2'):
        yield flags + ' ^x$ -', b'\xef\xbb\xbf' + b'q'*8189 + b'\nx\0' + b'z'*80000, 0
    # After-context alone retains a gap line. At 64 KiB the selected x
    # must be delivered before the following binary block, with or without BOM.
    for bom in (b'', b'\xef\xbb\xbf'):
        head = bom + b'q\n' + b'q'*65531
        for flags in ('-A1', '-A2', '-m2 -A1', ''):
            yield flags + ' ^x$ -', head + b'\nx\nq\0', 0
        # Check the inherited offset both when x finishes the buffer and
        # when the preceding incomplete line forces the buffer to grow.
        # Two free bytes after sliding the gap line still trigger an 8 KiB
        # physical read. The remaining bytes form a later decoder block.
        for flags in ('-A1', '-m2 -A1'):
            yield flags + ' ^x$ -', head + b'qq\nx\nq\0x\n' + b'z'*85000 + b'\nx\n', 0
        for at in (8190, 8192, 65533, 65536):
            payload = bom + b'q\n' + b'q'*(at-2) + b'\nx\nq\0x\n' + b'z'*85000 + b'\nx\n'
            yield '-A1 ^x$ -', payload, 0
    # Matches already delivered by a previous read do not turn a later
    # binary block into a match. Keep searching for the second x.
    for k in (8200, 65540):
        for flags in ('-m2', '-m2 -E utf-8', '-m1 -A2'):
            yield flags + ' ^x$ -', b'x\n' + b'z'*k + b'\0yb\n' + b'w'*70000 + b'\nx\n', 0
    # Keep the unprinted prefix of the next context group, including
    # the extra line for the gap separator, across the first read.
    for before in (1, 2):
        for gap in (0, 1, 5):
            yield f'-m2 -B{before} ^x$ -', b'x\n' + b'q\n'*gap + b'z'*8200 + b'\0x\n' + b'a'*80000, 0
    yield '-m2 -B1 --no-context-separator ^x$ -', b'x\nq\n' + b'z'*8200 + b'\0x\n' + b'a'*80000, 0
    # Binary detection covers the entire last read, even when a NUL
    # follows the final selected line. Earlier reads must stay visible.
    for flags in ('-m2', '-m2 -B1', '-m2 -B2', '-m2 -C1', '-m1 -A3'):
        for tail in (b'foo\0', b'foo\n', b'foo\nb\0'):
            yield flags + ' ^x$ -', b'x\ny\n' + b'z'*8200 + b'\nx\n' + tail + b'w'*70000 + b'\nx\n', 0
    # stdin is buffered even with --mmap. After the first 64 KiB a
    # mapped file would check a different record for this match.
    yield '-q --mmap ^b$ -', b'z'*66000 + b'\na\0b\n' + b'a'*160000 + b'\naxb\n', 0
    # --files-without-match still consumes the rest, unless -m has
    # reached its own limit and the requested trailing context is complete.
    for flags in ('', '-q', '-m1', '-m2', '-m1 -A2', '-l'):
        yield '--files-without-match ' + flags + ' hit -', b'hit\ny\n' + b'a'*8400 + b'\n', 0
    yield '-l --files-without-match hit -', b'hit\ny\n' + b'a'*8400 + b'\n', 0
    # Count and list options replace each other. Only the last mode
    # determines the read limit, output and exit status.
    modes = ('-l', '-c', '--count-matches', '--files-without-match')
    for left, right in permutations(modes, 2):
        yield f'{left} {right} x -', b'xx\ny\n' + b'a'*8400 + b'\n', 0
    # Quiet can reuse complete records, but must still check an
    # unterminated tail exactly once at EOF, without inventing an empty row.
    yield '-q ^hit$ -', b'other\n'*1500 + b'hit', 0
    yield '-q ^$ -', b'other\n'*1500, 0
    yield '-qv ^hit$ -', b'hit\n'*3000, 0
    yield '-q ^hit$ -', b'other\0hit', 0
    yield '-q --null-data ^hit$ -', b'other\nmore\0hit', 0
    yield '-q --crlf ^hit$ -', b'other\r\nhit\r\n', 0
    yield '-q ^hit$ -', b'\xef\xbb\xbfhit', 0
    yield '-q ^hit$ -', b'\xff\xfeh\0i\0t\0', 0
    yield '-q ^é$ -', b'x'*8190 + b'\n' + 'é'.encode(), 0
    yield '-q -j1 ^hit$ - sample', b'miss\n', 0
    yield '-q -j1 hit - sample', b'miss\n', 0
    yield '-q -j1 --no-messages hit missing -', b'hit\n', 0
    yield '-q -j1 --no-messages hit missing -', b'miss\n', 0
    # Parse unsigned limits at host width before bounding them to the input.
    for flags in ('--after-context=2147483648', '-B18446744073709551615',
                  '-M=+12', '-m0 -m1', '-m1 -m0', '--max-filesize=8G'):
        yield f'-q {flags} hit -', data, 8
    # The byte limit applies to search data, not patterns. File names and
    # zero counts still go through the normal printer with an empty input.
    for args in ('-q --max-bytes=0 hit -', '--max-bytes 1 --max-bytes 0 hit -',
                 '--max-bytes 0 --max-bytes 10 hit -', '--max-bytes=0 -c --include-zero hit -',
                 '-j1 --max-bytes=0 --files-without-match hit - sample',
                 '--max-bytes=0 -f - sample', '-E=utf8 hit -'):
        yield args, data, 8
    yield 'hit', data, len(data)
    yield 'hit -', data, len(data)+3
    for args in invalid_options():
        yield args, data, 8


def invalid_options():
    # Validate in argv order, before consuming search data, patterns or paths.
    # A later valid value must not hide an earlier invalid occurrence.
    for flags in ('-Abad', '-Bbad', '-Cbad', '-Mbad', '-mbad', '-jbad', '-dbad',
                  '--maxdepth=bad', '--max-bytes 1K', '--after-context=',
                  '-qM=bad', '-m0 -Mbad', '-Abad -A1', '-M1 -Mbad', '-Bbad -Abad',
                  '--max-columns=bad -Cbad', '-A-1', '-m18446744073709551616',
                  '--max-filesize=bad', '--regex-size-limit=2k', '--dfa-size-limit=+1',
                  '--max-filesize=18446744073709551615G', '--colors bad -Abad',
                  '-Abad --colors bad', '--colors=match:fg:0xff -Mbad', '--colors=bad -m0',
                  '-E= -Mbad', '--encoding= -Mbad', '-Mbad --encoding=', '-E latin1 -Mbad'):
        yield f'-q {flags} hit -'
    # An earlier invalid style wins even when a later value is also bad.
    for other in ('-E=', '--colors=bad', '-Mbad'):
        yield f'-q --colors=match:style:bad {other} hit -'
        yield f'-q {other} --colors=match:style:bad hit -'
    yield '-q --colors=match:style:nobold -Mbad hit -'
    yield '-q --colors=match:style:BOLD -Mbad hit -'
    for value in ('match:STYLE:bad', 'match:style', 'foo:style:bad', 'match:ZZ', 'MATCH:FG'):
        yield f'-q -f - --colors={value} sample'
    yield '-q --colors=foo:style:Bold hit -'
    yield '-q --colors=foo:style:Bold -Mbad hit -'
    yield '-q --colors=Match:Style:BOLD -Mbad hit -'
    yield '-q --colors=MATCH:NONE -Mbad hit -'
    yield '-q hit - -M'
    yield '-q -f - -Abad sample'
    yield '-q --in - -Mbad hit'


def pipe_cases():
    for args in invalid_options():
        yield args, b'', b'', True
    # Each tuple contains the prefix and the last write before checking for
    # termination. The writer stays open until after that check.
    for args in ('-m0 hit -', 'hit - -', '-q --max-bytes=0 hit -',
                 '--max-bytes=0 --files-without-match hit -'):
        yield args, b'', b'', True
    for args in ('-q hit -', '-m1 hit -', '-m1 hit', '-l hit -', '-c -m1 hit -',
                 '-m1 -nb hit -', '-m1 -B1 hit -'):
        yield args, b'other\nhi', b't next\n', True
    yield '-q hit -', b'hi', b't\n', True
    yield '-m1 --crlf hit -', b'hit\r', b'\n', True
    yield '-m1 --null-data hit -', b'hit', b'\0', True
    yield '-q -v hit -', b'hit\n', b'other\n', True
    yield '-m1 hit -', b'\xef\xbb', b'\xbfhit\n', True
    yield '-m2 hit -', b'hit\n', b'new hit\n', True
    yield '-m1 -A1 hit -', b'hit\n', b'other\n', True
    yield '-m2 ^x$ -', (b'x\nq\n', b'qq\0', b'v\n'), b'x\n', True
    yield '-m2 -A1 ^x$ -', (b'x\nq\n', b'qq\0', b'v\n'), b'x\n', True
    # Keep reading until the stop row is complete, but do not wait
    # for another context row or for EOF.
    yield '--stop-on-nonmatch -m1 -A1 -n x -', b'x\nx', b'\n', True
    yield '--stop-on-nonmatch -m1 -A3 -n x -', b'x\nx', b'\n', True
    yield '--stop-on-nonmatch -m1 --passthru -n x -', b'x\ny', b'\n', True
    yield '--stop-on-nonmatch -A2 -n x -', b'x\nx\n', b'y\n', True
    yield '--stop-on-nonmatch -c x -', b'y\nx\n', b'y\n', True
    yield '--stop-on-nonmatch -n x -', b'x\nx\n', b'y', False
    # A single hit can exit immediately on the fast path. The second
    # hit reaches the slow path, which needs one more complete record.
    yield '--stop-on-nonmatch -m1 -n x -', b'xx', b'\n', True
    yield '--stop-on-nonmatch -m2 -n x -', b'x\nx\n', b'y\n', True
    # Binary matches terminate only the standard printer. Summary
    # printers and --text must wait for the next complete record.
    for flags in ('-m1 -A1', '-m2', '--passthru'):
        yield f'--stop-on-nonmatch --stats {flags} x -', b'', b'\0x\n', True
    for flags in ('-c', '-l', '-q', '--count-matches', '--files-without-match', '--text'):
        yield f'--stop-on-nonmatch --stats {flags} x -', b'\0x\n', b'y\n', True
    yield '--stop-on-nonmatch --stats -v -n x -', b'x\nz', b'\ny\0', True
    # One write hides q as binary context. In two writes the same q has
    # already been delivered before the NUL arrives.
    yield '-m2 -A2 ^x$ -', b'', b'x\nq\nqq\0', True
    yield '-m2 -A2 ^x$ -', b'x\nq', b'\nqq\0', True
    yield '-m2 -A2 ^x$ -', b'x\nq\n', b'qq\0', True
    yield '-m2 ^x$ -', b'x\nq\nqq\0', b'x\n', True
    yield '-m1 ^x$ -', b'', b'x\nq\nqq\0', True
    yield '-A2 ^x$ -', b'', b'x\nq\nqq\0', True
    yield '-A2 ^x$ -', b'x\nq\n', b'qq\0', True
    yield '^x$ -', b'x\nq\nqq\0', b'x\n', True
    # Deliver the final five bytes in one write spanning the buffer boundary.
    for bom in (b'', b'\xef\xbb\xbf'):
        head = bom + b'q\n' + b'q'*65531
        chunks = tuple(head[i:i+8192] for i in range(0, len(head), 8192))
        for flags in ('-A1', '-A2'):
            yield flags + ' ^x$ -', chunks, b'\nx\nq\0', True
    # Keep the BOM skip across an incomplete first record and a later NUL.
    yield '^x$ -', b'\xef\xbb\xbf', b'x\0', True
    yield '-E utf-8 ^x$ -', b'\xef\xbb\xbfx', b'\0', True
    yield '-m1 -A2 ^x$ -', b'x\nq\n', b'qq\0', True
    yield '-q a.b -', b'a\0b\n', b'axb\n', True
    yield '-m1 a.b -', b'a\0b\n', b'axb\n', True
    yield '-m1 --text a.b -', b'a\0b', b'\n', True
    yield '-q ^a$ -', b'a', b'\0b', True
    yield '--files-without-match hit -', b'hit\n', b'other\n', False
    yield '-m1 -A2 --files-without-match hit -', b'hit\n', b'other\n', False
    yield '-m1 -A2 --files-without-match hit -', b'hit\n', b'other\nx\n', True
    yield '-l -c x -', b'xx\n', b'y\n', False
    yield '-l --count-matches x -', b'xx\n', b'y\n', False
    yield '-c -l x -', b'y\n', b'xx\n', True
    yield '-q hit -', b'other\n', b'hit', False
    yield 'hit -', b'other\nhi', b't next\n', False
    yield '-m1 hit -', b'other\n', b'no\n', False


def search_output(args, data):
    if '--stats' not in args:
        return data
    # Retain the records, match counts and logical search position.
    # The elapsed time and other summary fields are outside this check.
    stats = re.search(rb'(?ms)\A(.*?^\d+ matched lines\n).*?^(\d+ bytes searched)\n', data)
    if not stats:
        raise ValueError(('missing search statistics', args, data))
    return stats.groups()


def via_pipe(command, prefix, last, root):
    with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, bufsize=0) as proc:
        try:
            early = False
            segments = prefix if isinstance(prefix, tuple) else (prefix,) if prefix else ()
            for segment in segments:
                os.write(proc.stdin.fileno(), segment)
                try:
                    proc.wait(timeout=0.1)
                    return 'exited after prefix', proc.returncode
                except subprocess.TimeoutExpired:
                    pass
            if last:
                os.write(proc.stdin.fileno(), last)
            try:
                proc.wait(timeout=0.6)
                early = True
            except subprocess.TimeoutExpired:
                pass
            out, err = proc.communicate(timeout=3)
            return early, proc.returncode, search_output(command, out), err
        finally:
            if proc.poll() is None:
                proc.kill()


def inherited(app, kind, root):
    # A socket with no explicit path supplies data. /dev/null must
    # instead search the working directory. Only one file is present.
    reader, writer = socket.socketpair()
    with reader, writer:
        writer.sendall(b'hit socket\n')
        writer.shutdown(socket.SHUT_WR)
        source = reader if kind == 'socket' else subprocess.DEVNULL
        p = subprocess.run([app, '--no-ignore', 'hit'], cwd=root, stdin=source,
                           capture_output=True, timeout=3)
        return p.returncode, p.stdout, p.stderr


def check(candidate, reference, root):
    (root/'sample').write_bytes(b'sample\nother\nhit here\n')
    controls = files = pipes = 0
    invalid = set(invalid_options())
    for kind, expected in (('socket', b'hit socket\n'), ('null', b'sample:hit here\n')):
        want, got = [inherited(app, kind, root) for app in (reference, candidate)]
        if want != (0, expected, b''):
            raise ValueError(('unexpected reference', kind, want))
        if want == got:
            controls += 1
        else:
            print(kind, want, got)
    for args, data, pos in file_cases():
        results = []
        for app in (reference, candidate):
            input_path = root/('input.gz' if args.endswith(' input.gz') else 'input')
            input_path.write_bytes(data)
            with input_path.open('rb', buffering=0) as source:
                source.seek(pos)
                p = subprocess.run([app, *args.split()], cwd=root, stdin=source, capture_output=True, timeout=3)
                results.append((p.returncode, search_output(args.split(), p.stdout), p.stderr, source.tell()))
        want, got = results
        if args in invalid:
            if want[:2] != (2, b'') or b'flag ' not in want[2] or want[3] != pos:
                raise ValueError(('unexpected flag error', args, want))
        elif '--no-messages' in args:
            if want != (0 if b'hit' in data else 2, b'', b'', len(data)):
                raise ValueError(('unexpected quiet error', args, want))
        elif want[0] not in (0, 1, 2) or (want[0] == 2) != (b'stdin' in want[2]):
            raise ValueError(('unexpected reference', args, want))
        if want == got:
            files += 1
        else:
            print('file', args, len(data), pos, repr(want)[:120], repr(got)[:120], want[3], got[3])
    for args, prefix, last, early in pipe_cases():
        want, got = [via_pipe([app, *args.split()], prefix, last, root) for app in (reference, candidate)]
        if args in invalid and (want[:3] != (True, 2, b'') or b'flag ' not in want[3]):
            raise ValueError(('unexpected pipe flag error', args, want))
        if want[0] != early or want[1] not in (0, 1, 2):
            raise ValueError(('unexpected reference', args, want))
        if want == got:
            pipes += 1
        else:
            print('pipe', args, repr(prefix)[:120], last, want, got)
    print('rg stdin controls', controls, '/ 2 files', files, '/ 394 pipes', pipes, '/ 116')
    return int(controls != 2 or files != 394 or pipes != 116)


if __name__ == '__main__':
    os.environ.pop('RIPGREP_CONFIG_PATH', None)
    with tempfile.TemporaryDirectory() as tmp:
        sys.exit(check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(tmp)))
