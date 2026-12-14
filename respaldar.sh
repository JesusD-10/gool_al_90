#!/bin/sh
set -eu
umask 077
base=${GOOL_ARCHIVOS:-/datos}
privado=${GOOL_DATA:-$base/privado}
destino="$base/respaldos"
hoy=$(date -u +%F)
mkdir -p "$destino"
[ ! -d "$destino/$hoy" ] || exit 0
tmp=$(mktemp -d "$destino/.parcial.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/privado"
# Copiar archivos ordinarios antes de tomar la instantánea de las cuentas.
(cd "$privado" && tar --exclude='*.sqlite*' -cf - .) > "$tmp/privado.tar"
tar -xf "$tmp/privado.tar" -C "$tmp/privado"
rm "$tmp/privado.tar"
for db in "$privado"/*.sqlite; do
    [ -f "$db" ] || continue
    sqlite3 -readonly "$db" ".timeout 15000" ".backup '$tmp/privado/$(basename "$db")'"
done
sqlite3 -readonly "$base/vivo.sqlite" ".timeout 15000" ".backup '$tmp/vivo.sqlite'"
mv -T "$tmp" "$destino/$hoy"
find "$destino" -mindepth 1 -maxdepth 1 -type d -name '????-??-??' -mtime +6 -exec rm -rf {} +
