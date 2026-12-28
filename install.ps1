<#
Installs mcptoolkit-for-codesys without cloning the repository.

Run it in PowerShell:

    irm https://raw.githubusercontent.com/zbest1000/mcptoolkit-for-codesys/main/install.ps1 | iex

It puts the server in its own folder under %LOCALAPPDATA%, then adds it to the
MCP clients found on this PC (Claude Desktop, Claude Code, Cursor). Run it again
to update.

Settings, as parameters when you run the downloaded file, or as environment
variables when you pipe it:

    -Ref      MCPTOOLKIT_INSTALL_REF   branch or tag to install (default: main)
    -Sp       MCPTOOLKIT_SP            CODESYS service pack to use, e.g. 22
    -Dir      MCPTOOLKIT_INSTALL_DIR   install folder
    -NoSetup  MCPTOOLKIT_NO_SETUP=1    install only, leave the client configs alone

It needs Python 3.11 or newer and does not need Git or administrator rights.
#>
param(
    [string]$Ref = $env:MCPTOOLKIT_INSTALL_REF,
    [string]$Sp = $env:MCPTOOLKIT_SP,
    [string]$Dir = $env:MCPTOOLKIT_INSTALL_DIR,
    [switch]$NoSetup
)

# Each step checks its own exit code. "Stop" would turn a harmless warning from
# Python into a failure on Windows PowerShell 5.
$ErrorActionPreference = "Continue"
$repo = "zbest1000/mcptoolkit-for-codesys"
if (-not $Ref) { $Ref = "main" }
if (-not $Dir) { $Dir = Join-Path $env:LOCALAPPDATA "mcptoolkit-for-codesys" }
if ($env:MCPTOOLKIT_NO_SETUP -eq "1") { $NoSetup = $true }

function Find-Python {
    # The py launcher first, newest version first, then whatever "python" is.
    $tries = @(
        @("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"), @("py", "-3"),
        @("python"), @("python3")
    )
    foreach ($try in $tries) {
        $exe = $try[0]
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        $rest = @($try | Select-Object -Skip 1)
        $path = & $exe @rest -c "import sys; print(sys.executable if sys.version_info >= (3, 11) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $path) { return "$path".Trim() }
    }
    return $null
}

function Install-Server {
    $python = Find-Python
    if (-not $python) {
        Write-Host "Python 3.11 or newer was not found."
        Write-Host "Install it from https://www.python.org/downloads/ and run this again."
        $script:InstallCode = 1; return
    }
    Write-Host "Python: $python"

    $venv = Join-Path $Dir "venv"
    $venvPython = Join-Path $venv "Scripts\python.exe"
    $update = Test-Path $venvPython
    if (-not $update) {
        Write-Host "Creating $venv"
        & $python -m venv $venv
        if ($LASTEXITCODE -ne 0) { Write-Host "Could not create the folder for the server."; $script:InstallCode = 1; return }
    }

    $source = "https://github.com/$repo/archive/$Ref.zip"
    Write-Host "Installing from $source"
    # Remove the old copy first so an update with the same version number still lands.
    if ($update) { & $venvPython -m pip uninstall --yes --quiet mcptoolkit-for-codesys }
    & $venvPython -m pip install --quiet --disable-pip-version-check --upgrade $source
    if ($LASTEXITCODE -ne 0) { Write-Host "The install failed. See the messages above."; $script:InstallCode = 1; return }

    $server = Join-Path $venv "Scripts\mcptoolkit-for-codesys.exe"
    if (-not (Test-Path $server)) { Write-Host "The install finished but $server is missing."; $script:InstallCode = 1; return }
    Write-Host "Installed: $server"

    if ($NoSetup) {
        Write-Host "Client setup skipped. To do it later: `"$server`" setup"
        $script:InstallCode = 0; return
    }

    $setupArgs = @("setup")
    if ($Sp) { $setupArgs += @("--sp", $Sp) }
    & $server @setupArgs
    $script:InstallCode = $LASTEXITCODE
}

# In a piped run "exit" would close the PowerShell window, so the exit code is
# only set when this file was started as a script.
$script:InstallCode = 1
Install-Server
if ($PSCommandPath) { exit $script:InstallCode }
