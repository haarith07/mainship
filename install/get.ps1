# Puts mainship on a Windows computer and starts it. No Python or git needed.
#     irm https://www.mainship.co/get.ps1 | iex
# Everything goes in one folder, mainship in your user folder. Run it again to update: your cameras and history stay. To remove it, delete that folder and the desktop icon.
& {
  $ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $dir = if ($env:MAINSHIP_DIR) { $env:MAINSHIP_DIR } else { Join-Path $HOME 'mainship' }
  $src = if ($env:MAINSHIP_SRC) { $env:MAINSHIP_SRC } else { 'https://github.com/haarith07/mainship/archive/refs/heads/main.zip' }
  # that folder name is taken by something else: leave it alone and use the next one
  if (-not $env:MAINSHIP_DIR -and (Test-Path $dir) -and ((Test-Path (Join-Path $dir '.git')) -or -not (Test-Path (Join-Path $dir 'start.py')))) { $dir = Join-Path $HOME 'mainship-app'; Write-Host "The folder $HOME\mainship is already in use, so mainship goes in $dir." }
  if (Test-Path (Join-Path $dir '.git')) { Write-Host "$dir is a git copy already. Start it with: py start.py"; return }
  if ((Test-Path $dir) -and -not (Test-Path (Join-Path $dir 'start.py'))) { Write-Host "There is already something else in $dir. Move it first."; return }
  $tmp = Join-Path ([IO.Path]::GetTempPath()) ('mainship-' + [Guid]::NewGuid().ToString('N')); New-Item -ItemType Directory $tmp | Out-Null
  try {
    Write-Host "`nGetting mainship ..."
    Invoke-WebRequest -UseBasicParsing $src -OutFile "$tmp\mainship.zip"; [IO.Compression.ZipFile]::ExtractToDirectory("$tmp\mainship.zip", "$tmp\new")
    $new = (Get-ChildItem "$tmp\new" -Directory | Select-Object -First 1).FullName
    if (-not (Test-Path "$new\start.py")) { Write-Host 'The download was not complete. Run it again.'; return }
    New-Item -ItemType Directory -Force "$dir\.run\bin" | Out-Null; Copy-Item "$new\*" $dir -Recurse -Force
    if (-not (Test-Path "$dir\.run\bin\uv.exe")) {
      $cpu = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'aarch64' } else { 'x86_64' }
      Invoke-WebRequest -UseBasicParsing "https://github.com/astral-sh/uv/releases/download/0.14.0/uv-$cpu-pc-windows-msvc.zip" -OutFile "$tmp\uv.zip"
      $want = if ($cpu -eq 'aarch64') { '8499027486706f43a068b484e8ff22cc2eafe84d9207da46de848832544ff404' } else { '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f' }      # the fingerprints of uv 0.14.0, checked against its makers' signature. Not Get-FileHash: some computers can't load it
      if ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([IO.File]::ReadAllBytes("$tmp\uv.zip"))).Replace('-', '') -ne $want) { throw 'A download was damaged or changed, so it was thrown away.' }
      [IO.Compression.ZipFile]::ExtractToDirectory("$tmp\uv.zip", "$tmp\uv"); Copy-Item (Get-ChildItem "$tmp\uv" -Recurse -Filter uv.exe | Select-Object -First 1).FullName "$dir\.run\bin\uv.exe"
    }
  } catch { Write-Host "It could not be downloaded: $($_.Exception.Message)`nCheck the internet connection and run it again."; return }
  finally { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
  # a small starter, made on this computer: double-click it next time
  Set-Content "$dir\mainship.bat" "@echo off`r`ntitle mainship`r`ncd /d `"%~dp0`"`r`n.run\bin\uv.exe run -q --no-project --python 3.12 start.py`r`nif errorlevel 1 pause" -Encoding ASCII
  try { $s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'mainship.lnk')); $s.TargetPath = "$dir\mainship.bat"; $s.WorkingDirectory = $dir; $s.Save(); Write-Host 'Next time, double-click mainship on your desktop.' } catch { Write-Host "Next time, open $dir\mainship.bat" }
  if (-not $env:MAINSHIP_NO_START) { & "$dir\mainship.bat" }
}
