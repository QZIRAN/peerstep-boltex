#!/usr/bin/env bash
# Run only in the disposable Linux job, never on a user's desktop.
set -euo pipefail
[[ $CI == 1 && $PEERSTEP_DIR == /*/peerstep && -z ${DISPLAY:-} ]]
root=$PWD
mkdir -m700 "$PEERSTEP_DIR"
cd "$PEERSTEP_DIR"
export HOME=$PWD/home TMPDIR=$PWD/tmp XDG_RUNTIME_DIR=$PWD/runtime
mkdir -m700 "$HOME" "$TMPDIR" "$XDG_RUNTIME_DIR" kit deps packages "$root/evidence"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
sha=ef14265c0bc314514f5bffd8a0f490b27ece7ab7
curl -fsSL --retry 2 "https://codeload.github.com/SparcleHQ/bolt-apps/tar.gz/$sha" | tar -xz -C kit --strip-components=1
cli=kit/toolkit/bin/bolt-apps.mjs
app=$root/peerstep
node "$cli" lint "$app" --personal
node "$cli" check "$app"
node "$cli" verify "$app"
node "$cli" keygen --out signer.pem >/dev/null
notes="Runs Python and sends the public package name and two releases to registry.npmjs.org via HTTPS GET. Node and peer pins stay local."
node "$cli" pack "$app" --personal --notes "$notes" --key signer.pem --out peerstep.boltpack
rm -- signer.pem
node "$cli" verify peerstep.boltpack
sha256sum peerstep.boltpack > peerstep.sha256
python3 -I -B "$root/test_plan.py"
python3 -I -B "$root/test_live.py"

# All additional packages come from signed Ubuntu indexes and are extracted
# in the temporary directory. No elevated command, system install or service.
mkdir -p lists/partial cache/archives/partial
for suite in noble noble-updates noble-security; do
  echo "deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu $suite main universe"
done > ubuntu.list
opts=(-o Dir::State::lists="$PWD/lists" -o Dir::Cache="$PWD/cache"
      -o Dir::Etc::sourcelist="$PWD/ubuntu.list" -o Dir::Etc::sourceparts=-
      -o Acquire::Languages=none -o Acquire::Retries=2)
apt-get "${opts[@]}" update -qq
# WebKit expects its helper processes at fixed absolute paths. Construct
# a temporary read-only image from the extracted files. No host installation.
image=ubuntu@sha256:b70dd3c4c01054b2d52f59986b17a9b070612a0a8eee1bc8a8dde885bd120e18
docker run --rm --network none --read-only --cap-drop ALL --security-opt=no-new-privileges \
  --user 1000:1000 "$image" cat /var/lib/dpkg/status > base.status
opts+=(-o Dir::State::status="$PWD/base.status")
apt-get "${opts[@]}" -s --no-install-recommends install minisign xdotool openbox tesseract-ocr tesseract-ocr-eng \
  ca-certificates fonts-dejavu-core fontconfig xkb-data x11-xkb-utils xauth xvfb dbus-x11 dbus-daemon \
  libgl1-mesa-dri libegl-mesa0 xdg-dbus-proxy libglib2.0-bin glib-networking gsettings-desktop-schemas \
  gnome-keyring libsecret-1-0 libsecret-tools dbus-bin python3 python3-gi gir1.2-gtk-3.0 ffmpeg \
  shared-mime-info adwaita-icon-theme libgdk-pixbuf2.0-bin libgtk-3-bin \
  tar gzip libarchive-tools \
  libayatana-appindicator3-1 libwebkit2gtk-4.1-0 \
  | awk '$1=="Inst"{print $2}' > needed
if [[ -s needed ]]; then
  (cd packages && xargs apt-get "${opts[@]}" -qq download < ../needed)
  for f in packages/*.deb; do dpkg-deb -x "$f" deps; done
fi
(
export PATH="$PWD/deps/usr/bin:$PATH"
lib="$PWD/deps/usr/lib/x86_64-linux-gnu"
LD_LIBRARY_PATH="$lib" glib-compile-schemas deps/usr/share/glib-2.0/schemas
# Populate only the temporary image data used by the native GTK file chooser.
LD_LIBRARY_PATH="$lib" update-mime-database deps/usr/share/mime
test -s deps/usr/share/mime/mime.cache
if [[ -x deps/usr/bin/gtk-update-icon-cache ]]; then
  LD_LIBRARY_PATH="$lib" gtk-update-icon-cache -f -t deps/usr/share/icons/Adwaita
fi
mkdir -p deps/etc/ssl/certs
cat deps/usr/share/ca-certificates/mozilla/*.crt > deps/etc/ssl/certs/ca-certificates.crt
base=https://github.com/SparcleHQ/sparcle.app/releases/download/v1.0.5
file=Bolt-Enterprise-1.0.5-x86_64-unknown-linux-gnu.AppImage
for f in SHA256SUMS SHA256SUMS.minisig; do curl -fsSL --retry 2 -o "$f" "$base/$f"; done
# Current manifest key from https://sparcle.app/trust/verify-download/
LD_LIBRARY_PATH="$lib" minisign -Vm SHA256SUMS -P 'RWQBt+ogkSEKs9EHr6yPmogrPedM92bneMQlz4SZS2bpSfzhABNpJ7vk'
awk -v f="$file" '$2==f || $2=="*"f {print $1 "  " f}' SHA256SUMS > chosen.sha
[[ $(wc -l < chosen.sha) == 1 ]]
curl -fsSL --retry 2 -o "$file" "$base/$file"
sha256sum -c chosen.sha
echo "e651bd9d70360d01adb5d4b8ad713fa5d003279236f12e82f894297ce7e0c6cf  $file" | sha256sum -c -
# Keep the verified payload intact. Extract only in the non-root container.
cp "$file" Boltex.AppImage
chmod 0555 Boltex.AppImage
)
test -x deps/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/WebKitNetworkProcess
test -x Boltex.AppImage
# Some Ubuntu archives still have top-level lib/ or bin/ entries.
# Preserve the base image's usr-merge symlinks and overlay only real paths.
for sub in lib lib64 bin sbin; do
  if [[ -d deps/$sub && ! -L deps/$sub ]]; then
    mkdir -p "deps/usr/$sub"
    cp -an "deps/$sub/." "deps/usr/$sub/"
  fi
done
test -x deps/usr/bin/Xvfb
test -x deps/usr/bin/python3 || test -L deps/usr/bin/python3
test -s deps/etc/ssl/certs/ca-certificates.crt
# Extract without network access into an empty job-local build directory.
# Keep the running container's temporary storage non-executable.
mkdir -m700 build
docker run --rm --network none --read-only --cap-drop ALL --security-opt=no-new-privileges \
  --user "$(id -u):$(id -g)" --workdir /stage \
  --volume "$PWD/build:/stage:rw" --volume "$PWD/Boltex.AppImage:/input.AppImage:ro" \
  "$image" /input.AppImage --appimage-extract > /dev/null
test -f build/squashfs-root/AppRun || { echo "AppRun missing"; exit 1; }
test -x build/squashfs-root/AppRun || { echo "AppRun is not executable"; exit 1; }
echo "AppImage extracted and launcher present"
mv deps Boltex.AppImage build/
cp "$root/ci/gui.py" peerstep.boltpack peerstep.sha256 build/
chmod 644 build/peerstep.boltpack
cat > build/Dockerfile <<DOCKER
FROM $image
COPY deps/usr/ /usr/
COPY deps/etc/ /etc/
# Keep owner-only AppImage files accessible to the extracting user's
# counterpart in the read-only container. Do not change file modes.
COPY --chown=1000:1000 Boltex.AppImage /test/
COPY --chown=1000:1000 squashfs-root/ /opt/boltex/
COPY gui.py peerstep.boltpack peerstep.sha256 /test/
USER 1000
DOCKER
docker build --network=none --tag peerstep-check:local build
# The only shared directory is the dedicated evidence directory. No devices,
# host display, ports, secrets or socket are passed through to the application.
chmod 0770 "$root/evidence"
docker run --rm --init --read-only --user "1000:$(id -g)" --cap-drop ALL \
  --security-opt=no-new-privileges --pids-limit 768 --shm-size 384m \
  --tmpfs /tmp:rw,nosuid,nodev,size=1800m --volume "$root/evidence:/evidence:rw" \
  peerstep-check:local bash -euc '
    export LANG=C.UTF-8 CI=1 PEERSTEP_DIR=/tmp/peerstep PEERSTEP_EVIDENCE=/evidence
    export NO_AT_BRIDGE=1
    mkdir -m700 "$PEERSTEP_DIR"
    cd "$PEERSTEP_DIR"
    export HOME=$PWD/home TMPDIR=$PWD/tmp XDG_RUNTIME_DIR=$PWD/runtime
    mkdir -m700 "$HOME" "$TMPDIR" "$XDG_RUNTIME_DIR"
    # Supply only the verified archive in a dedicated file chooser directory.
    export XDG_CONFIG_HOME="$HOME/.config" XDG_CACHE_HOME="$HOME/.cache"
    export XDG_DATA_HOME="$HOME/.local/share" XDG_STATE_HOME="$HOME/.local/state"
    mkdir -m700 -p "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$HOME/Downloads"
    echo "XDG_DOWNLOAD_DIR=\"$HOME/Downloads\"" > "$XDG_CONFIG_HOME/user-dirs.dirs"
    cd "$HOME/Downloads"
    cp /test/peerstep.boltpack .
    sha256sum -c /test/peerstep.sha256
    gzip -t peerstep.boltpack
    tar -xOzf peerstep.boltpack bundle.json > "$TMPDIR/gnu.json"
    bsdtar -xOzf peerstep.boltpack bundle.json > "$TMPDIR/bsd.json"
    test -s "$TMPDIR/gnu.json"
    cmp "$TMPDIR/gnu.json" "$TMPDIR/bsd.json"
    python3 -I -c "import json,sys; data=json.load(open(sys.argv[1])); assert data[\"manifest_count\"] == 3" "$TMPDIR/gnu.json"
    echo "Both archive readers confirmed bundle.json with three manifests"
    # Record whether the picker actually delivers the file. Only this
    # disposable input has an old access time, the archive is unchanged.
    touch -a -d "yesterday" peerstep.boltpack
    cd "$PEERSTEP_DIR"
    test -w /evidence
    test -x /opt/boltex/AppRun
    test -O /opt/boltex/AppRun
    test ! -w /opt/boltex/AppRun
    if test -e /opt/boltex/usr/bin/bolt; then
      test -x /opt/boltex/usr/bin/bolt
      echo "Unprivileged launcher and application executable on read-only image"
    fi
    export PEERSTEP_APP=/opt/boltex/AppRun
    # Extracted packages do not run the update-alternatives scripts.
    # Use the reference BLAS and LAPACK libraries from the signed archives.
    libs=/usr/lib/x86_64-linux-gnu
    test -r "$libs/blas/libblas.so.3"
    test -r "$libs/lapack/liblapack.so.3"
    export LD_LIBRARY_PATH="$libs/blas:$libs/lapack"
    ffmpeg -version > /dev/null
    ffprobe -version > /dev/null
    loader="$libs/gdk-pixbuf-2.0/gdk-pixbuf-query-loaders"
    if test -x "$loader"; then
      "$loader" > "$TMPDIR/loaders.cache"
      export GDK_PIXBUF_MODULE_FILE="$TMPDIR/loaders.cache"
    fi
    python3 -I -c "from gi.repository import Gio; assert Gio.content_type_guess(\"a.png\", None)[0] == \"image/png\""
    test -x /usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/WebKitNetworkProcess
    python3 -I -c "import ssl; assert ssl.create_default_context().get_ca_certs()"
    export GDK_BACKEND=x11 LIBGL_ALWAYS_SOFTWARE=1 OMP_THREAD_LIMIT=1
    export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
    # The settings panel takes the entire display. External decorations
    # would place the last part of the application outside X11 bounds.
    cat > wm.xml <<XML
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <keyboard/>
  <theme><keepBorder>no</keepBorder></theme>
  <applications>
    <application class="*"><decor>no</decor></application>
  </applications>
</openbox_config>
XML
    timeout 175s xvfb-run -a -s "-screen 0 1440x960x24 -nolisten tcp" \
      dbus-run-session -- /usr/bin/python3 -u /test/gui.py
  '
