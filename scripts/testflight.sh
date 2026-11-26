#!/bin/sh
# Archive a Release build and upload it to App Store Connect / TestFlight.
#
#   scripts/testflight.sh            # archive + upload
#   scripts/testflight.sh --no-upload  # archive + export an .ipa only
#
# Needs Config/Secrets.xcconfig with DEVELOPMENT_TEAM, TIDE_BUNDLE_ID and an
# App Store Connect API key (command-line xcodebuild can't upload with the
# Apple ID signed in to Xcode):
#   ASC_KEY_ID = <key ID>
#   ASC_ISSUER_ID = <issuer ID>
# with the key itself at ~/.appstoreconnect/private_keys/AuthKey_<key ID>.p8
# (or ASC_KEY_PATH = /path/to/AuthKey.p8). Make one in App Store Connect ›
# Users and Access › Integrations › Team Keys, role App Manager.
# The build number is a UTC timestamp, so every upload is unique without
# editing project.yml.
set -eu
cd "$(dirname "$0")/.."

DEST=upload
[ "${1:-}" = "--no-upload" ] && DEST=export

TEAM=$(sed -n 's/^DEVELOPMENT_TEAM *= *\([A-Z0-9]*\).*/\1/p' Config/Secrets.xcconfig | tail -1)
[ -n "$TEAM" ] || { echo "DEVELOPMENT_TEAM missing from Config/Secrets.xcconfig" >&2; exit 1; }
secret() { sed -n "s/^$1 *= *\([^ ]*\).*/\1/p" Config/Secrets.xcconfig | tail -1; }
KEY_ID=$(secret ASC_KEY_ID); ISSUER=$(secret ASC_ISSUER_ID); KEY_PATH=$(secret ASC_KEY_PATH)
[ -n "$KEY_PATH" ] || KEY_PATH="$HOME/.appstoreconnect/private_keys/AuthKey_$KEY_ID.p8"
AUTH=""
if [ -n "$KEY_ID" ] && [ -n "$ISSUER" ] && [ -f "$KEY_PATH" ]; then
  AUTH="-authenticationKeyPath $KEY_PATH -authenticationKeyID $KEY_ID -authenticationKeyIssuerID $ISSUER"
elif [ "$DEST" = upload ]; then
  echo "No App Store Connect API key: set ASC_KEY_ID and ASC_ISSUER_ID in Config/Secrets.xcconfig" >&2
  echo "and put the key at $KEY_PATH (see the top of this script)." >&2
  exit 1
fi
BUILD=$(date -u +%Y%m%d%H%M)
OUT=build/testflight/$BUILD
mkdir -p "$OUT"

cat > "$OUT/ExportOptions.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>method</key><string>app-store-connect</string>
	<key>destination</key><string>$DEST</string>
	<key>teamID</key><string>$TEAM</string>
	<key>signingStyle</key><string>automatic</string>
	<key>manageAppVersionAndBuildNumber</key><false/>
	<key>uploadSymbols</key><true/>
</dict>
</plist>
PLIST

xcodegen generate
xcodebuild archive \
  -project TideForecast.xcodeproj -scheme TideForecast -configuration Release \
  -destination 'generic/platform=iOS' -archivePath "$OUT/TideForecast.xcarchive" \
  -allowProvisioningUpdates $AUTH CURRENT_PROJECT_VERSION="$BUILD"
xcodebuild -exportArchive \
  -archivePath "$OUT/TideForecast.xcarchive" -exportPath "$OUT" \
  -exportOptionsPlist "$OUT/ExportOptions.plist" -allowProvisioningUpdates $AUTH

echo "Build $BUILD: $DEST done ($OUT)"
