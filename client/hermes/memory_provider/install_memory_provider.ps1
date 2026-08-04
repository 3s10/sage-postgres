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
Write-Host "Done. Set memory.provider: sage-postgres in your Hermes config and restart."
Write-Host ""
Write-Host "If you create sage.env, restrict permissions:"
Write-Host "  icacls `"$env:USERPROFILE\.hermes\sage.env`" /inheritance:r /grant:r `"${env:USERNAME}:(R)`""
Write-Host ""
Write-Host "Verify with:"
Write-Host "  hermes memory status"
