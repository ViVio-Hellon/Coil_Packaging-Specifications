# Start from Start.vbs and from the exe itself on a machine without Python. ASCII only (Windows PowerShell 5.1).
# PATH holds only the Windows folders, and none of them may have python / pythonw / py.
param([Parameter(Mandatory = $true)][string]$Dir)
$ErrorActionPreference = 'Stop'
$Dir = (Resolve-Path $Dir).Path
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\Wbem;$env:SystemRoot\System32\WindowsPowerShell\v1.0"
foreach ($n in 'PYTHONHOME', 'PYTHONPATH', 'pythonLocation') { Remove-Item "Env:$n" -ErrorAction SilentlyContinue }
foreach ($n in 'python', 'python3', 'pythonw') {
    if (Get-Command $n -ErrorAction SilentlyContinue) { throw "$n is still on PATH" }
}
$env:COIL_QUIET = '1'
$env:LOCALAPPDATA = Join-Path $env:TEMP ('coil no python ' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force $env:LOCALAPPDATA | Out-Null
$exe = Join-Path $Dir 'CoilPackagingSpec.exe'
$fail = 0
function Status { $t = & $exe --status | Out-String; return ($t.Trim() | ConvertFrom-Json) }
function Try-Start([string]$Label, [string]$File, [string]$Arguments, [string]$Mode) {
    $p = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $env:TEMP -PassThru -WindowStyle Hidden
    $s = $null
    for ($i = 0; $i -lt 120; $i++) { $s = Status; if ($s.state -eq 'ready') { break }; Start-Sleep -Milliseconds 500 }
    Write-Host ("{0}: state={1} mode={2} pid={3}" -f $Label, $s.state, $s.mode, $s.pid)
    if ($s.state -ne 'ready' -or $s.mode -ne $Mode) { $script:fail++ }
    if ($s.pid) {
        $kids = @(Get-CimInstance Win32_Process | Where-Object { $_.ParentProcessId -eq $s.pid } | ForEach-Object { $_.Name })
        Write-Host ("  children: " + ($kids -join ', '))
        if ($kids -match '^py') { $script:fail++ }
    }
    $q = Start-Process -FilePath $exe -ArgumentList '--stop' -Wait -PassThru
    if ($q.ExitCode -ne 0) { Write-Host "  stop: exit $($q.ExitCode)"; $script:fail++ }
}
Try-Start 'Start.vbs' "$env:SystemRoot\System32\wscript.exe" ('"' + (Join-Path $Dir 'Start.vbs') + '"') 'browser'
Try-Start 'exe' $exe '--launcher-protocol 1' 'desktop'
$left = @(Get-ChildItem -Recurse -File $Dir | Where-Object { $_.Name -match '\.py|python' })
if ($left.Count) { Write-Host ("left: " + ($left.Name -join ', ')); $fail++ }
if ($fail) { Write-Host "FAILED: $fail"; exit 1 }
Write-Host 'no-python start: all passed'
