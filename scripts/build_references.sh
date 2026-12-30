#!/usr/bin/env bash
# Ubuntu 26.04 x86_64, unprivileged CI toolchain container. Use a fresh WORK.
set -euo pipefail
if [[ $# != 1 || ( $1 != ledger && $1 != queue ) ]]; then
    echo "usage: $0 ledger|queue" >&2
    exit 2
fi
: "${WORK:?}" "${EVIDENCE:?}"
[[ "$WORK" == /* && "$EVIDENCE" == /* ]] || { echo 'WORK and EVIDENCE must be absolute' >&2; exit 2; }
export LC_ALL=C TZ=UTC
mkdir -p "$WORK/upstream" "$EVIDENCE"
cd "$WORK/upstream"

checkout() {
    mkdir "$1"
    git init -q "$1"
    git -C "$1" fetch -q --no-tags --depth=1 "https://github.com/$2.git" "$3"
    git -C "$1" checkout -q --detach "$3"
    test "$(git -C "$1" rev-parse HEAD)" = "$3"
    printf '%s%s\t%s\n' "$2" "${4:-}" "$3" >> "$EVIDENCE/upstream.tsv"
}

# Lock the Ubuntu release packages to the original Linux receipts.
deps="$WORK/$1-deps"
prefix="$deps/usr"
libs="$prefix/lib/x86_64-linux-gnu"
mkdir "$deps"
if [[ $1 == ledger ]]; then
    checkout ledger ledger/ledger 81c26c7b97cb511a5d274dd4017a289ef820877b
    cat > "$deps/packages.sha256" <<'DEBS'
9f4cc6f77e7c09929f80fc5534b638b95d257a90d6bf43c59d2232514759eb9d  cmake-data_4.2.3-2ubuntu2_all.deb
87c496f1e37b64bc0b4ad9c5fe0e75c09655f5399ed39695b876afba55becc61  cmake_4.2.3-2ubuntu2_amd64.deb
b3102c29375ebd01f71243e93cf55525ab3a5b359d07fbf62e995971754596da  libarchive13t64_3.8.5-1ubuntu2_amd64.deb
e7a23549e4c401013d51f039971a21b9b3a05c2a965a014671d4752a3164a193  libboost-date-time1.90-dev_1.90.0-6ubuntu1_amd64.deb
d6b44817e6164d5cce95db724936fe7f3cd5d277b242276ee62bc3e15f7050b2  libboost-iostreams1.90-dev_1.90.0-6ubuntu1_amd64.deb
0acb6839e36940db6924739ebbddd82d256a30ce3b68d9bce5fbba280f90d40c  libboost-random1.90-dev_1.90.0-6ubuntu1_amd64.deb
ba2c8d844faf986c038333c8c5eb9dc8f5cdc15e0fb9a8e751891f9900a1aadf  libboost-regex1.90-dev_1.90.0-6ubuntu1_amd64.deb
7b89698c907fd5d33ccd439674fa53803139923822181c87b910579827aca379  libboost1.90-dev_1.90.0-6ubuntu1_amd64.deb
241347f05c984b5fdf71180d0cfe86f83a8249ceda218329cb3119f0a7ad30e7  libbz2-dev_1.0.8-6build2_amd64.deb
b43e38f2d5ae4aa38471e1b3f90ed63e96c2ce614ffe496cdcd72f9944e87a4a  libgmp-dev_2%3a6.3.0+dfsg-5ubuntu2_amd64.deb
335d24663b21e07b3850565d70d173399cf8b9bb59ad3be17bd5c98e9fadce0a  libicu-dev_78.2-2ubuntu1_amd64.deb
c8b97930f9e365d6d00978144b468ac8397ef07d2fb2c453869f05fc3a98c4ca  libicu78_78.2-2ubuntu1_amd64.deb
2b42b79a81f9407d0ae9650541dca2e416b76b6ad9f7794737bac8c6d6f56823  libjsoncpp26_1.9.6-5_amd64.deb
249eb64e3eb242c2c74b253570712284ae8549a2da97943d08fbd71a6446afd8  libmpfr-dev_4.2.2-3_amd64.deb
cb935821161fdfdbd30afdbcb8ceeab736f9a4df84f02df883a41d911951e398  librhash1_1.4.6-1.1_amd64.deb
5c9b857d7d6a0c22b30dae45d518b375452cf7c663fc9381e3f0760ba3fb8cce  libuv1t64_1.51.0-2ubuntu1_amd64.deb
6d81369284ba3fd094f635fe6b9f8dfc71baaca36c1f758fe62244839e25ecf0  libzstd-dev_1.5.7+dfsg-3_amd64.deb
DEBS
else
    checkout beanstalkd beanstalkd/beanstalkd 25085c5f090031fd7110613a77fd6f816681d801
    checkout bean-legacy beanstalkd/beanstalkd b4dbe7ec2ac6193c262b49cfdaede31a1af0e5f5 @v1.4.6
    cat > "$deps/packages.sha256" <<'DEBS'
900191f1ce84b1b70efc3333ddb0c1a17e00b2e425ce2b7a85ba240edec979de  libevent-dev_2.1.12-stable-10build2_amd64.deb
DEBS
fi

# Use the signed release pocket without installing packages system-wide.
(
    mkdir -p "$deps/lists/partial"
    cd "$deps"
    echo 'deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu resolute main universe' > ubuntu.list
    echo '#clear APT::Update::Post-Invoke;' > apt.conf
    apt=(apt-get -c "$deps/apt.conf" -o Dir::State::lists="$deps/lists" -o Dir::Cache="$deps"
         -o Dir::Etc::sourcelist="$deps/ubuntu.list" -o Dir::Etc::sourceparts=- -o Acquire::Retries=3)
    "${apt[@]}" -o APT::Update::Error-Mode=any update
    packages=()
    while IFS=' _' read -r _ name version _; do
        # apt escapes epoch separators in downloaded filenames.
        packages+=("$name=${version//%3a/:}")
    done < packages.sha256
    "${apt[@]}" download "${packages[@]}"
    sha256sum --check --strict packages.sha256
    cp packages.sha256 "$EVIDENCE/$1-debs.sha256"
    while read -r _ package; do
        dpkg-deb --fsys-tarfile "$package" | python3 -c \
            'import sys, tarfile; tarfile.open(fileobj=sys.stdin.buffer, mode="r|").extractall(filter="data")'
    done < packages.sha256
)

if [[ $1 == queue ]]; then
    make -C beanstalkd -j 2 CC=clang USE_SYSTEMD=no CFLAGS="-std=gnu17" beanstalkd
    beanstalkd/beanstalkd -v
    mkdir -p "$WORK/extended/legacy-bin"
    legacy="$WORK/extended/legacy-bin/real-1.4.6"
    (
        cd bean-legacy
        # version.sh depends on git describe. Use the pinned release's version
        # without fetching a mutable tag. Libevent 2 moved the callback, and
        # glibc must declare dprintf before the old macro takes effect.
        printf '#define VERSION "1.4.6"\n' > config.h
        clang -O2 -std=gnu17 -include stdio.h -DHAVE_STDINT_H=1 -DHAVE_FDATASYNC=1 -DHAVE_POSIX_FALLOCATE=1 \
            -Dev_callback=ev_evcallback.evcb_cb_union.evcb_callback -I"$prefix/include" \
            beanstalkd.c binlog.c conn.c job.c ms.c net.c port.c pq.c primes.c prot.c tube.c util.c \
            "$libs/libevent.a" -o "$legacy"
    )
    test "$("$legacy" -v)" = "beanstalkd 1.4.6"
    (cd "$WORK" && sha256sum upstream/beanstalkd/beanstalkd extended/legacy-bin/real-1.4.6) > "$EVIDENCE/queue.sha256"
    exit 0
fi

mkdir -p bin
# The harness strips LD_LIBRARY_PATH. Embed the search path for ICU including
# indirect libicudata, and use the image's own GMP and MPFR runtime libraries.
(
    export PATH="$prefix/bin:$PATH" LD_LIBRARY_PATH="$libs"
    cmake -S ledger -B ledger-build -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
        -DBUILD_LIBRARY=OFF -DBoost_USE_STATIC_LIBS=ON -DCMAKE_PREFIX_PATH="$prefix" \
        -DGMP_LIB=/usr/lib/x86_64-linux-gnu/libgmp.so.10 -DMPFR_LIB=/usr/lib/x86_64-linux-gnu/libmpfr.so.6 \
        -DCMAKE_CXX_FLAGS_RELEASE="-O2 -DNDEBUG" -DCMAKE_EXE_LINKER_FLAGS="-L$libs -Wl,--disable-new-dtags" \
        -DCMAKE_BUILD_RPATH="$libs"
    grep -Fx '#define HAVE_BOOST_REGEX_UNICODE 1' ledger-build/system.hh
    cmake --build ledger-build --parallel 2 --target ledger
)
cp ledger-build/ledger bin/ledger
bin/ledger --version | grep -F 'Ledger 3.4.1-20251025 (Release)'
(cd "$WORK" && sha256sum upstream/bin/ledger) > "$EVIDENCE/ledger.sha256"
