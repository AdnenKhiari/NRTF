#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
#  ReTeqFusion — Self-signed TLS certificate generation
#  Generates: CA + server cert for EMQX
#
#  Usage:
#    bash certs/gen-certs.sh              — full CA + server gen
#    bash certs/gen-certs.sh --server-only <HOST_IP>  — regen server
#                             cert only (keeps existing CA) with
#                             HOST_IP added to IP SANs.
#    Example: bash certs/gen-certs.sh --server-only 192.168.1.50
# ─────────────────────────────────────────────────────────────
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

DAYS=3650
BITS=4096
SUBJECT_CA="/C=TN/ST=Tunis/L=Tunis/O=ReTeqFusion/CN=ReTeqFusion-CA"

SERVER_ONLY=false
HOST_IP=""

if [[ "${1:-}" == "--server-only" ]]; then
    SERVER_ONLY=true
    HOST_IP="${2:-}"
    if [[ -z "$HOST_IP" ]]; then
        echo "Usage: $0 --server-only <HOST_IP>"
        exit 1
    fi
fi

_build_server_cert() {
    local ip="$1"
    local cn="${ip:-reteq-emqx}"
    echo "Generating server key and CSR (CN=$cn)..."
    openssl genrsa -out server.key "$BITS" 2>/dev/null
    openssl req -new -key server.key -out server.csr \
        -subj "/C=TN/ST=Tunis/L=Tunis/O=ReTeqFusion/CN=${cn}"

    # Build SAN extension — add HOST_IP as IP.2 when provided
    local san="DNS:localhost,DNS:emqx,DNS:reteq-emqx,IP:127.0.0.1"
    if [[ -n "$ip" ]]; then
        san="${san},IP:${ip}"
    fi

    cat > server-ext.cnf <<EXTEOF
[req]
req_extensions = v3_req
[v3_req]
subjectAltName = ${san}
EXTEOF

    openssl x509 -req -days "$DAYS" \
        -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
        -out server.crt -extfile server-ext.cnf -extensions v3_req

    rm -f server.csr server-ext.cnf
    echo "✓ Server certificate signed."
}

if $SERVER_ONLY; then
    echo "── Server-only regeneration (CA unchanged) ──────────"
    if [[ ! -f ca.crt || ! -f ca.key ]]; then
        echo "Error: ca.crt / ca.key not found — run without --server-only first"
        exit 1
    fi
    _build_server_cert "$HOST_IP"
else
    echo "── Full generation: CA + server ─────────────────────"
    echo "Generating CA key and certificate..."
    openssl genrsa -out ca.key "$BITS" 2>/dev/null
    openssl req -new -x509 -days "$DAYS" \
        -key ca.key -out ca.crt -subj "$SUBJECT_CA"
    echo "✓ CA certificate created."
    _build_server_cert ""
fi

echo ""
echo "Certificates in $DIR:"
echo "  ca.crt      — CA  (embed in ESP32 firmware as PROGMEM)"
echo "  server.crt  — EMQX server certificate"
echo "  server.key  — EMQX server private key (keep secret)"
echo ""
echo "CA fingerprint:"
openssl x509 -in ca.crt -fingerprint -noout -sha256
echo ""
echo "Server SANs:"
openssl x509 -in server.crt -noout -text | grep -A2 "Subject Alternative"
