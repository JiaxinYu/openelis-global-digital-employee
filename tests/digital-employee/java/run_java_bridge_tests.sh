#!/usr/bin/env bash
set -euo pipefail

# Standalone Java QA Verification Harness for OpenELIS Spring Boot Bridge
# Compiles the ACTUAL production classes:
#   - DigitalEmployeeContextSigner.java
#   - DigitalEmployeeProperties.java
#   - DigitalEmployeeBridgeController.java
# against minimal compile-time stubs and executes full assertions + cross-language
# HMAC verification with Python's verify_bridge_headers.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
PROD_SRC="$REPO_ROOT/src/main/java/org/openelisglobal/digitalemployee"
BUILD_DIR="$SCRIPT_DIR/build"

rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR"

echo "[QA-JAVA] Compiling stubs + production DigitalEmployee Java Bridge + QA Verifier..."
find "$SCRIPT_DIR/stubs" -name "*.java" > "$BUILD_DIR/sources.txt"
find "$PROD_SRC" -name "*.java" >> "$BUILD_DIR/sources.txt"
echo "$SCRIPT_DIR/DigitalEmployeeBridgeVerifier.java" >> "$BUILD_DIR/sources.txt"

javac -encoding UTF-8 -d "$BUILD_DIR" @"$BUILD_DIR/sources.txt"

echo "[QA-JAVA] Running DigitalEmployeeBridgeVerifier..."
java -cp "$BUILD_DIR" org.openelisglobal.digitalemployee.DigitalEmployeeBridgeVerifier
