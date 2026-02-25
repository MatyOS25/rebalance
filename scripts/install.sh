#!/bin/bash
# install.sh — Deploy the VLAN rebalancer FreeRADIUS hook module.
#
# This script must be run as root. It symlinks the rlm_python module config
# from the project directory into the FreeRADIUS configuration tree and
# enables the module. It does NOT restart FreeRADIUS — do that manually
# after verifying the configuration.
#
# Usage: sudo bash scripts/install.sh

set -euo pipefail

FR_DIR=/etc/freeradius/3.0
PROJ_DIR=/opt/radius-rebalancer

# ---------------------------------------------------------------------------
# Preflight checks
# ---------------------------------------------------------------------------

if [[ ! -d "$PROJ_DIR" ]]; then
    echo "ERROR: Project directory '$PROJ_DIR' not found." >&2
    echo "       Deploy the project to $PROJ_DIR first." >&2
    exit 1
fi

if [[ ! -d "$FR_DIR" ]]; then
    echo "ERROR: FreeRADIUS directory '$FR_DIR' not found." >&2
    echo "       Is FreeRADIUS 3.x installed? (apt install freeradius)" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Symlink mods-available/python-rebalancer
# ---------------------------------------------------------------------------

echo "Symlinking module config into $FR_DIR/mods-available/ ..."
ln -sf "$PROJ_DIR/freeradius/mods-available/python-rebalancer" \
       "$FR_DIR/mods-available/python-rebalancer"
echo "  OK: $FR_DIR/mods-available/python-rebalancer -> $PROJ_DIR/freeradius/mods-available/python-rebalancer"

# ---------------------------------------------------------------------------
# Enable the module: symlink mods-available -> mods-enabled
# ---------------------------------------------------------------------------

echo "Enabling module (symlinking into $FR_DIR/mods-enabled/) ..."
ln -sf "$FR_DIR/mods-available/python-rebalancer" \
       "$FR_DIR/mods-enabled/python-rebalancer"
echo "  OK: $FR_DIR/mods-enabled/python-rebalancer -> $FR_DIR/mods-available/python-rebalancer"

# ---------------------------------------------------------------------------
# Check Mikrotik vendor dictionary
# ---------------------------------------------------------------------------

if ! grep -qi "mikrotik" "$FR_DIR/dictionary" 2>/dev/null; then
    echo ""
    echo "WARNING: Mikrotik vendor dictionary not found in $FR_DIR/dictionary."
    echo "         The Mikrotik-Rate-Limit reply attribute will NOT work without it."
    echo "         Add the following line to $FR_DIR/dictionary:"
    echo "           \$INCLUDE /usr/share/freeradius/dictionary.mikrotik"
    echo ""
fi

# ---------------------------------------------------------------------------
# Next steps
# ---------------------------------------------------------------------------

echo ""
echo "Module installed. Next steps:"
echo ""
echo "  1. Add 'python-rebalancer' to the post-auth section of your default site."
echo "     See $PROJ_DIR/freeradius/sites-available/rebalancer-post-auth for details."
echo ""
echo "  2. Verify the configuration with:"
echo "       freeradius -CX"
echo ""
echo "  3. Run 'systemctl restart freeradius' to apply changes."
echo ""
