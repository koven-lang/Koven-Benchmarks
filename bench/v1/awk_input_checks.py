"""Compare GoAWK CLI status, streams and the entire sandbox for each invocation."""
from pathlib import Path
import json, subprocess, sys, tempfile

GET = 'BEGIN { print (getline a), a }'
WRITE = 'BEGIN { print "note" > ARGV[1] } {print $0}'


def cases():
    for args in (['-f','missing','-E'], ['-fmissing','-E'], ['-f','missing','-f'],
                 ['-f','missing','-Escript'], ['-f','script','-E','missing']):
        yield args, WRITE, {}, b'', 1
    for flags, name in ((['-E','script'],'file=1'), (['-Escript'],'file=1'), (['-f','script'],'file')):
        args = [*flags, name]
        old = {name:b'prior\n'}
        yield args, GET, {}, b'', 0
        yield args, GET, old, b'', 0
        yield args, 'BEGIN { a="old"; print (getline a), a; print (getline a), a, FILENAME, FNR, NR }', {}, b'stdin\n', 0
        yield args, 'BEGIN { $0="old"; print (getline), $0 } {print $0}', {}, b'stdin\n', 0
        yield [*args,'ok'], 'BEGIN { print (getline a), a } {print $0, FILENAME, FNR, NR}', {'ok':b'next\n'}, b'', 0
        yield [*flags,'ok',name], '{ print $0; print (getline a), a, FILENAME, FNR, NR }', {'ok':b'first\n'}, b'no\n', 0
        yield args, '{print "unexpected"} END { print "end" }', {}, b'', 1
        yield args, 'BEGIN { print "other" > "out" } { print $0 }', {}, b'', 1
        yield args, 'BEGIN { print "no read" }', {}, b'', 0
        for files in ({}, old):
            yield args, WRITE, files, b'', 0
            yield args, WRITE.replace(' > ', ' >> '), files, b'', 0
            yield args, 'BEGIN { print "note" > ARGV[1]; print (getline a), a, FILENAME }', files, b'', 0
            yield args, 'BEGIN { print "note" > ARGV[1]; print "second" > ARGV[1] } {print $0}', files, b'', 0
            for flush in ('fflush(ARGV[1])', 'fflush()', 'close(ARGV[1])'):
                yield args, 'BEGIN { print "note" > ARGV[1]; print '+flush+'; print "after" > ARGV[1] } {print $0}', files, b'', 0
    yield ['-Escript','file=1'], 'BEGIN { print "note" > "./file=1" } {print $0}', {}, b'', 0
    yield ['-Escript','unused'], 'BEGIN { ARGV[1]="x=1"; print "note" > ARGV[1] } {print $0}', {'unused':b'keep'}, b'', 0


    for ending in (b'\n\n', b'\r\n\r\n'):
        # EOF consumes skipped blank lines even if the next getline changes RS.
        source = ('BEGIN { RS=""; print (getline x < "f"); RS=":"; print (getline y < "f"),length(y); '
                  'print close("f"); print (getline y < "f"),length(y) }')
        yield ['-fscript'], source, {'f':ending}, b'', 0
    for first in (b'first\n', b'first', b'first\nsecond\n'):
        for action in ('', 'nextfile', 'print (getline b),b,NR,FNR'):
            source = ('{ print NR,FNR,FILENAME,$0; if (NR==1) { print "next" >> "./f"; '
                      'close("./f"); '+action+' } }')
            yield ['-fscript','f','g'], source, {'f':first,'g':b'last\n'}, b'', 0
    for rs in ('(?i)1','(?i)中','(?i)ß','(?i)İ','(?i)ı'):
        source = ('BEGIN {RS="'+rs+'"; getline x < "f"; print "live" >> "./f"; close("./f"); '
                  'print x,(getline y < "f"),length(y)}')
        yield ['-fscript'], source, {'f':('seed'+rs[-1]+'\n').encode()}, b'', 0
    for end in (b'\n\n',b'\n\r\n',b'\r\n\n',b'\r\n\r\n',b'\r\r\n\n',b'\r\r',b'\r\n',b'\n'):
        source = ('BEGIN {RS=""; getline x < "f"; print "live" >> "./f"; close("./f"); '
                  'print x,length(RT),(getline y < "f"),length(y),length(RT)}')
        yield ['-fscript'], source, {'f':b'seed'+end}, b'', 0
    # Truncation leaves precisely the bytes buffered after the second record.
    for prefix in (b'one\n',b'1\n',b'12345\n'):
        source = ('BEGIN {getline x < "f"; getline x < "f"; print "new" > "./f"; '
                  'close("./f"); print (getline y < "f"),y}')
        data = prefix+b'a'*(65536-len(prefix))+b'\nlast\n'
        yield ['-fscript'], source, {'f':data}, b'', 0
    for end in (b'\n', b'\r\n'):
        source = 'BEGIN { RS=""; getline x < "f"; print length(x),length(RT) }'
        yield ['-fscript'], source, {'f':b'\n'*65536+b'abc'+end}, b'', 0
    # Array reads evaluate the subscript once and insert only missing cells.
    yield ['-fscript'], (
        '{ a[1]=$1; print a[++i],i,a[1],(1 in b); '
        'print "[" b[i++] "]",i,(1 in b),length(b),a[1],(2 in b) }'), {}, b'kept\n', 0
    yield ['-fscript'], (
        '{ a["NF",""]=7; print a["NF",""],a["NF","x"],length(a),a["NF",""],NF,$1 }'
    ), {}, b'first second\n', 0
    # If a subscript skips the record, the read must leave the array untouched.
    yield ['-fscript'], 'function f(){next} { print a[f()] } END{print length(a)}', {}, b'row\n', 0
    yield from input_modes()
    yield from streams()
    for args, source, status in directories():
        yield args, source, {'ok': b'first\n', 'tail': b'last\n'}, STDIN, status


READ = 'BEGIN { print (getline t), FILENAME, NR, FNR; print (getline t), t, FILENAME, NR, FNR }'
LOOP = '{ print $0, FILENAME, NR, FNR } END { print "end" }'
STDIN = b'stdin\n'


def directories():
    for flags in (['-Escript'], ['-f','script']):
        for names in (['.'], ['./','ok'], ['ok','.'], ['missing','.'], ['missing'], ['missing','ok']):
            yield [*flags,*names], READ, 0
        for names in (['.'], ['ok','.'], ['.','ok'], ['missing']):
            yield [*flags,*names], LOOP, 1
        yield [*flags,'.','ok'], 'BEGIN { print (getline t), FILENAME; print "note" > "out" } '+LOOP, 1
        yield [*flags,'ok','.','tail'], '{ print $0, FILENAME; if (NR==1) { print (getline t), FILENAME, FNR; nextfile } }', 0
        yield [*flags,'.'], 'BEGIN { $0="old"; print (getline), FILENAME, $0; print (getline), FILENAME, $0 }', 0
        yield [*flags,'missing'], 'BEGIN { print (getline t), FILENAME } '+LOOP, 0


def input_modes():
    # Each scanner snapshots the mode at open. NF and field references
    # consult the current mode only when fields are first requested.
    files = {'f':b'one,two 3\n"four\nfive",six\n', 'g':b'a\tb\n1\t2\n'}
    for before, after in (('', 'csv'), ('csv',''), ('csv','tsv'), ('csv','csv separator=|')):
        for first in ('', 'print NF,$1; '):
            source = ('{ if (NR==1) { '+first+'INPUTMODE="'+after+'" }; '
                      'print FILENAME,FNR,$0,NF,$1,$2 }')
            flags = ['-i',before] if before else []
            yield [*flags,'-fscript','f','g'], source, files, b'', 0

    # Turning on headers must not consume the next row of the current
    # file. The last actual header remains usable until replaced.
    rows = {'f':b'a,b\n1,2\n3,4\n', 'g':b'b,a\n5,6\n'}
    for mode in ('csv','csv header'):
        source = ('{ if (NR==1) INPUTMODE="csv header"; print FILENAME,FNR,NF,$1; '
                  'if (FILENAME=="g") print FIELDS[1],@"a" }')
        yield ['-i',mode,'-fscript','f','g'], source, rows, b'', 0
    for mode in ('','csv','tsv'):
        source = '{ print FILENAME,FNR,NF,FIELDS[1],@"a", @"b" }'
        yield ['-i','csv header','-fscript','f','INPUTMODE='+mode,'g'], source, rows, b'', 0

    source = ('{ if (NR==1) INPUTMODE="csv comment=!"; print FILENAME,FNR,NF,$1 }')
    yield ['-i','csv comment=#','-fscript','f','g'], source, {
        'f':b'a,b\n#skip\n!keep\n', 'g':b'#keep\n!skip\nx,y\n'}, b'', 0
    yield ['-fscript'], ('{ if (NR==1) INPUTMODE="csv header"; print FNR,NF,$0 }'), {}, files['f'], 0
    yield ['-i','csv header','-fscript','f'], (
        'BEGIN { getline x; print x,NF,@"a"; INPUTMODE="tsv"; getline; print NF,$1 }'), rows, b'', 0
    yield ['-i','csv','-fscript','f'], (
        '{ $0="1,2"; INPUTMODE="tsv"; print NF,$1; INPUTMODE="csv" }'), rows, b'', 0
    yield ['-i','csv','-fscript','f'], (
        'BEGIN { FS="," } { FS=" "; INPUTMODE=""; print NF,$2; INPUTMODE="csv" }'), rows, b'', 0

    # A CSV getline into a variable advances the scanner's field values
    # without resetting the string flags of fields assigned on this row.
    for assign in ('', '$1="01"; ', '$1="x"; ', '$2="03"; ', '$1="x"; NF=0; NF=2; '):
        source = ('{ '+assign+'getline x; if ($1==1) total+=$2; '
                  'print ($1==1),($2==3),$1,$2 } END { print total+0 }')
        yield ['-i','csv','-fscript'], source, {}, b'a,2\n01,03\n', 0
    yield ['-i','csv header','-fscript'], (
        '{ $1="01"; getline x; print (@"id"==1),@"id" }'), {}, b'id,b\na,2\n01,3\n', 0
    for line in (r'\ra,b',r'\rx',r'\r',r'\r\na,b',r'\r12,3'):
        source = 'BEGIN { $0="'+line+'"; print NF,length($1),$1,$2 }'
        yield ['-i','csv','-fscript'], source, {}, b'', 0

    # FIELDS is writable. Loading a new header invalidates all old names,
    # including those whose public entries the program has since removed.
    for change in ('delete FIELDS','FIELDS[1]="overridden"'):
        source = ('{ if (NR==1) { '+change+'; nextfile } print FIELDS[1],@"a",@"b" }')
        yield ['-i','csv header','-fscript','f','g'], source, {
            'f':b'a,b\n1,2\n', 'g':b'b,c\n3,4\n'}, b'', 0


def streams():
    """Yield (argv, AWK source, initial files, stdin bytes, reference status)."""
    main = 'BEGIN { RT="old"; RS=":"; print (getline t), "[" RT "]", FILENAME, NR, FNR }'
    redirect = 'BEGIN {print (getline t < ARGV[1]),close(ARGV[1])}'
    repeated = ('BEGIN { t="old"; RT="orig"; RS=":"; print (getline t < ARGV[1]), t, "[" RT "]"; '
                'print (getline t < ARGV[1]), t, FILENAME, NR, FNR, close(ARGV[1]), close(ARGV[1]); '
                'print (getline t < ARGV[1]), close(ARGV[1]) }')
    for flag in ('-Escript','-fscript'):
        for path, files in (('.',{}), ('missing',{}), ('empty',{'empty':b''})):
            yield [flag,path], main, files, b'stdin\n', 0
            yield [flag,path], redirect, files, b'stdin\n', 0
            yield [flag,path], repeated, files, b'stdin\n', 0
        for rs in ('','x+'):
            yield [flag,'.'], main.replace('RS=":"',f'RS="{rs}"'), {}, b'stdin\n', 0
        yield [flag,'.'], 'BEGIN { RS=":"; print (getline t), RT; RS=";"; print (getline t), RT }', {}, b'stdin\n', 0
        yield [flag,'.'], 'BEGIN { print (getline t < ARGV[1]); print "no" > ARGV[1] }', {}, b'', 1
        yield [flag,'.'], 'BEGIN { RT="a"; RS=":"; print (getline t),RT; RT="b"; print (getline t < ARGV[1]),RT,close(ARGV[1]); print (getline t),RT }', {}, b'', 0
        yield [flag,'ordinary'], 'BEGIN { RS=":"; print (getline t), t; RT="old"; print (getline t), RT }', {'ordinary':b'first:'}, b'', 0
        yield [flag,'ordinary'], redirect, {'ordinary':b'first\n'}, b'', 0
        for rs in (':','x+'):
            source = ('BEGIN { RT="old"; RS="'+rs+'"; print (getline t < ARGV[1]), RT, close(ARGV[1]); '
                      'print (getline t < ARGV[2]), t, RT, close(ARGV[2]) }')
            yield [flag,'.','ordinary'], source, {'ordinary':b'first:secondxx'}, b'', 0
        path = 'x=1' if flag=='-Escript' else 'out'
        for mode in ('-ocsv','-otsv'):
            yield ['-Ncrlf',mode,flag,path], r'BEGIN { print "a\rb","c\r\nd","e\nf" > ARGV[1] }', {}, b'', 0
            yield ['-Nraw',mode,flag,path], r'BEGIN { print "a\rb","c\r\nd","e\nf" > ARGV[1] }', {}, b'', 0
        for source in (
            r'BEGIN { print "a\r" > ARGV[1] }',
            r'BEGIN { OFS="\n"; print "a\r","b" > ARGV[1] }',
            r'BEGIN { OFS="\r"; print "a","\nb" > ARGV[1] }',
            r'BEGIN { $0="x\r"; print > ARGV[1] }',
            r'BEGIN { ORS="\r\n"; print "a\r" > ARGV[1] }',
            r'BEGIN { $1="x\n"; print length($0), $0 > ARGV[1] }',
        ):
            yield ['-Ncrlf',flag,path], source, {}, b'', 0
        for mode in ('-Ncrlf','-Nraw','-Nsmart'):
            args = [mode,flag,path]
            yield args, 'BEGIN { print "a" > ARGV[1] }', {}, b'', 0
            yield args, 'BEGIN { printf "a\\nb\\n" >> ARGV[1] }', {}, b'', 0
            yield args, 'BEGIN { print "a" > ARGV[1]; fflush(ARGV[1]) } { print $0 }', {}, b'', 0
            yield args, 'BEGIN { printf "a\\r\\nb\\n" >> ARGV[1]; print "c" >> ARGV[1] }', {path:b'prior\nlast\r\n'}, b'', 0
            yield args, 'BEGIN { print "a" > ARGV[1]; print close(ARGV[1]); printf "\\nb" >> ARGV[1] }', {path:b'old\n'}, b'', 0
            yield args, 'BEGIN { print "a" >> ARGV[1]; print fflush(); print "b" >> ARGV[1] }', {path:b'prior\n'}, b'', 0
            yield args, 'BEGIN { printf "\\nx" >> ARGV[1]; printf "\\n" >> ARGV[1] }', {path:b'prior\r'}, b'', 0
            yield args, 'BEGIN { print "first" > ARGV[1]; print "second" > ARGV[1] } { print $0 }', {path:b'old\n'}, b'', 0


def invoke(exe, args, source, files, data, root, run=subprocess.run):
    with tempfile.TemporaryDirectory(dir=root) as td:
        work = Path(td)
        (work/'script').write_text(source)
        folders = {(work/name).parent for name in files if '/' in name}
        for folder in folders:
            folder.mkdir(exist_ok=True)
        for name,content in files.items():
            (work/name).write_bytes(content)
        p = run([exe,*args], cwd=work, input=data, capture_output=True, timeout=4)
        if p.returncode < 0 or (work/'script').read_text() != source:
            raise ValueError((args, source, p))
        state = {str(f.relative_to(work)): f.read_bytes().hex() for f in sorted(work.rglob('*'))
                 if f != work/'script' and f not in folders}
        return dict(exit=p.returncode, stdout=p.stdout.hex(), stderr=p.stderr.hex(), files=state)


def run(ref, app, report):
    rows = []
    for args, source, files, data, status in cases():
        expected, actual = [invoke(exe,args,source,files,data,report.parent) for exe in (ref,app)]
        if expected['exit'] != status or bool(expected['stderr']) != bool(status):
            raise ValueError((args, source, expected))
        rows.append(dict(args=args, source=source, initial={k:v.hex() for k,v in files.items()},
                         stdin=data.hex(), reference=expected, candidate=actual, match=expected==actual))
    if len(rows) != 271 or len({(tuple(r["args"]), r["source"], tuple(r["initial"].items()), r["stdin"]) for r in rows}) != 271:
        raise ValueError(len(rows))
    report.write_text(json.dumps(rows,indent=2)+'\n')
    passed = sum(r['match'] for r in rows)
    print('I/O checks', passed, '/', len(rows))
    return int(passed != len(rows))


if __name__ == '__main__':
    sys.exit(run(*(Path(x).resolve() for x in sys.argv[1:])))
