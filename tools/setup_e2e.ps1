# CI (Windows): the installed program is updated by its Setup, as core/updater.py starts it.
$ErrorActionPreference = "Stop"
$dir = "$env:LOCALAPPDATA\RRS-setup-test"
$setup = "dist\installer\RRS-PartListStudio-Setup.exe"
Start-Process $setup -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/CURRENTUSER","/DIR=$dir" -Wait
$exe = "$dir\RRS Part List Studio.exe"
if (-not (Test-Path $exe)) { throw "not installed" }
$p = Start-Process $exe -PassThru
Start-Sleep 12
Set-Content "$dir\_internal\old-marker.txt" "old"; (Get-Item $exe).LastWriteTime = "2020-01-01"

# a second start brings the first program to the front and ends
$again = Start-Process $exe -PassThru
if (-not $again.WaitForExit(60000)) { throw "a second program with the same data stays open" }
if ($p.HasExited) { throw "the first program ended with the second start" }

# another user of this computer has the program open too: his program holds the file, Setup must wait for that one as well
$other = [IO.File]::Open($exe, "Open", "Read", "Read")
$s = Start-Process $setup -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/NOCLOSEAPPLICATIONS","/WAITPID=$($p.Id)","`"/TARGET=$exe`"","/REOPEN=1","/LOG=$env:RUNNER_TEMP\setup.log" -PassThru
Start-Sleep 8
if ($s.HasExited) { throw "Setup did not wait for the program" }
Stop-Process -Id $p.Id
Start-Sleep 5
if ($s.HasExited) { throw "Setup did not wait for the program of the other user" }
$other.Close()
$s.WaitForExit(240000) | Out-Null
Get-Content "$env:RUNNER_TEMP\setup.log" -Tail 25
Start-Sleep 12
if ((Get-Item $exe).LastWriteTime.Year -eq 2020) { throw "the program was not replaced" }
$now = Get-Process "RRS Part List Studio" -ErrorAction SilentlyContinue
if (-not $now) { throw "the program was not opened again" }
$now | Stop-Process
$left = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce" -ErrorAction SilentlyContinue
if ($left."RRS Part List Studio Update") { throw "the repair entry was left behind" }
"the installed program was updated by its Setup"
