<#
.SYNOPSIS
    Apply the board UI peripheral baseline (SPI5 LCD, CH455 keypad/display, keys)
    to ECG-Gen with STM32CubeMX in headless script mode (-q).

.DESCRIPTION
    Resolves the path-independent script tools/cubemx/add-ui-peripherals.txt,
    substitutes @PROJECT_DIR@, runs STM32CubeMX.exe through its bundled JRE
    (script mode only, never the GUI), waits for it and fails loudly on a
    non-zero exit code or on any command rejected with KO.

    The script is a fixed set of "set ..." commands followed by project generate,
    so running it on an already-configured project simply applies the same
    settings again.

.PARAMETER ProjectDir
    Directory containing ECG-Gen.ioc. Defaults to the repository root.

.PARAMETER CubeMxHome
    STM32CubeMX installation directory.

.EXAMPLE
    pwsh -File tools\cubemx\apply.ps1

.EXAMPLE
    pwsh -File tools\cubemx\apply.ps1 -ProjectDir C:\Temp\scratch\ECG-Gen
#>
[CmdletBinding()]
param(
    [string]$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
    [string]$CubeMxHome = 'C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeMX'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    [Console]::Error.WriteLine("ERROR: $Message")
    exit 1
}

$ProjectDir = (Resolve-Path -LiteralPath $ProjectDir).Path
$Ioc = Join-Path $ProjectDir 'ECG-Gen.ioc'
if (-not (Test-Path -LiteralPath $Ioc -PathType Leaf)) {
    Fail "ECG-Gen.ioc not found in '$ProjectDir'"
}

$Template = Join-Path $PSScriptRoot 'add-ui-peripherals.txt'
if (-not (Test-Path -LiteralPath $Template -PathType Leaf)) {
    Fail "CubeMX script template not found: $Template"
}

$Java = Join-Path $CubeMxHome 'jre\bin\java.exe'
$Jar = Join-Path $CubeMxHome 'STM32CubeMX.exe'
foreach ($f in @($Java, $Jar)) {
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) {
        Fail "STM32CubeMX installation is incomplete, missing: $f"
    }
}

# Resolve the token and stage the script/logs outside the repository.
$scriptText = [System.IO.File]::ReadAllText($Template, [System.Text.Encoding]::UTF8)
if ($scriptText -notmatch '@PROJECT_DIR@') {
    Fail "template $Template has no @PROJECT_DIR@ token"
}
$scriptText = $scriptText.Replace('@PROJECT_DIR@', $ProjectDir)

$runDir = Join-Path ([System.IO.Path]::GetTempPath()) 'ecg-gen-cubemx'
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$scriptFile = Join-Path $runDir 'resolved-script.txt'
$stdout = Join-Path $runDir 'cubemx-stdout.log'
$stderr = Join-Path $runDir 'cubemx-stderr.log'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($scriptFile, $scriptText, $utf8NoBom)

# Launch STM32CubeMX only in script mode (-q <script>, no UI). The bundled JRE
# is invoked with the same JVM options as the launcher's STM32CubeMX.l4j.ini.
$javaArgs = @(
    '--add-opens', 'java.desktop/java.awt=ALL-UNNAMED',
    '--add-exports', 'java.desktop/sun.awt=ALL-UNNAMED',
    '-Djavax.net.ssl.trustStoreType=WINDOWS-ROOT',
    '-Dfile.encoding=UTF8',
    '-jar', "`"$Jar`"",
    '-q', "`"$scriptFile`""
)

Write-Host "STM32CubeMX script mode: $Ioc"
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$proc = Start-Process -FilePath $Java -ArgumentList $javaArgs -WorkingDirectory $CubeMxHome `
    -RedirectStandardOutput $stdout -RedirectStandardError $stderr -NoNewWindow -Wait -PassThru
$sw.Stop()
$exitCode = $proc.ExitCode
Write-Host ("CubeMX exited with code {0} after {1:N1} s (log: {2})" -f $exitCode, $sw.Elapsed.TotalSeconds, $stdout)

if ($exitCode -ne 0) {
    if (Test-Path -LiteralPath $stdout) { Get-Content -LiteralPath $stdout -Encoding UTF8 -Tail 30 | ForEach-Object { [Console]::Error.WriteLine($_) } }
    if (Test-Path -LiteralPath $stderr) { Get-Content -LiteralPath $stderr -Encoding UTF8 -Tail 30 | ForEach-Object { [Console]::Error.WriteLine($_) } }
    Fail "STM32CubeMX exited with non-zero code $exitCode"
}
if ((Test-Path -LiteralPath $stderr) -and ((Get-Item -LiteralPath $stderr).Length -gt 0)) {
    Get-Content -LiteralPath $stderr -Encoding UTF8 -Tail 30 | ForEach-Object { [Console]::Error.WriteLine($_) }
    Fail "STM32CubeMX wrote to stderr, see $stderr"
}

# CubeMX's interactive interpreter answers OK/KO per command but still exits 0
# when a command is rejected, so verify every command was accepted.
$stdoutLines = Get-Content -LiteralPath $stdout -Encoding UTF8
# Script commands echoed by the interpreter (not log4j timestamped lines).
$commands = @($scriptText -split "`r?`n" | Where-Object { $_.Trim() -ne '' -and $_.Trim() -ne 'exit' })
$okCount = @($stdoutLines | Where-Object { $_.Trim() -eq 'OK' }).Count
$koLines = @()
for ($i = 0; $i -lt $stdoutLines.Count; $i++) {
    if ($stdoutLines[$i].Trim() -eq 'KO') {
        $prev = if ($i -gt 0) { $stdoutLines[$i - 1] } else { '?' }
        $koLines += $prev
    }
}
if ($koLines.Count -gt 0) {
    foreach ($k in $koLines) { [Console]::Error.WriteLine("  rejected: $k") }
    Fail ("STM32CubeMX rejected {0} script command(s)" -f $koLines.Count)
}
if ($okCount -ne $commands.Count) {
    Fail ("expected {0} accepted commands, CubeMX reported {1} OK" -f $commands.Count, $okCount)
}
if (@($stdoutLines | Where-Object { $_.Trim() -eq 'Bye bye' }).Count -ne 1) {
    Fail "STM32CubeMX script did not reach its exit command, see $stdout"
}

Write-Host ("CubeMX script OK: {0}/{1} commands accepted, code regenerated." -f $okCount, $commands.Count)
exit 0
