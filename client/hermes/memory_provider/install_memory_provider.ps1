# Install SAGE PostgreSQL MemoryProvider for Hermes Agent (Windows)
# Run from PowerShell as the user that runs Hermes

$HermesDir = if ($env:HERMES_DIR) { $env:HERMES_DIR } else { "$env:USERPROFILE\.hermes" }
$SrcDir = Split-Path -Parent $PSCommandPath

Write-Host "Hermes dir: $HermesDir"
Write-Host "Source:     $SrcDir"

# Verify Python has required deps
$python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
try {
    python -c "import sentence_transformers"
} catch {
    Write-Error "Python lacks sentence-transformers. Install it first: pip install sentence-transformers"
    exit 1
}

# Create plugin directory
$PluginDir = "$HermesDir\plugins\sage-postgres"
New-Item -ItemType Directory -Force -Path $PluginDir | Out-Null

# Copy plugin files
Copy-Item "$SrcDir\__init__.py" "$PluginDir\__init__.py" -Force
Copy-Item "$SrcDir\plugin.yaml" "$PluginDir\plugin.yaml" -Force

Write-Host ""
Write-Host "Done. Next steps:"
Write-Host "  1. Edit sage.env if needed (SAGE_BASE_URL, SAGE_API_KEY, SAGE_AGENT_ID)"
Write-Host "  2. hermes config set memory.provider sage-postgres"
Write-Host "  3. Restart the Hermes agent / gateway"
Write-Host ""
Write-Host "Verify:"
Write-Host "  hermes memory status"
Write-Host ""
Write-Host "Full guide: client/hermes/INSTALL.md"
