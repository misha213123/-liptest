param([ValidateSet('Install','Launch','Update')][string]$Mode='Install',[Parameter(Mandatory=$true)][string]$Launcher)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
$homeDir=Join-Path $env:LOCALAPPDATA 'AutoClipperDesktop'
New-Item -ItemType Directory -Force -Path $homeDir | Out-Null
$stateFile=Join-Path $homeDir 'settings.json'
$sessionFile=Join-Path $homeDir 'session.json'
$url='http://127.0.0.1:3000'
$repo='https://github.com/misha213123/-liptest.git'
function Ask([string]$message){
    return [System.Windows.Forms.MessageBox]::Show($message,'Auto-Clipper','YesNo','Question') -eq 'Yes'
}
function Refresh-Path {
    $env:Path=[Environment]::GetEnvironmentVariable('Path','Machine')+';'+[Environment]::GetEnvironmentVariable('Path','User')+';'+$env:Path
}
function Find-Exe([string]$name){
    $c=Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if($c){return $c.Source}
    return $null
}
function Require-Exe([string]$name,[string]$package){
    $found=Find-Exe $name
    if($found){return $found}
    $winget=Find-Exe 'winget.exe'
    if(!$winget -or !(Ask "Install required dependency $package using Windows Package Manager?")){throw "Missing $name. Install $package and open Auto-Clipper again."}
    & $winget install --id $package --exact --source winget --accept-package-agreements --accept-source-agreements | Out-Host
    Refresh-Path
    $found=Find-Exe $name
    if(!$found){throw "Dependency $package is not available yet. Open Auto-Clipper again after installation."}
    return $found
}
function Git-Run([string[]]$Arguments){
    & $git @Arguments | Out-Host
    if($LASTEXITCODE -ne 0){throw 'Git command failed. Your existing files have not been reset.'}
}
function Is-Repo([string]$folder){
    if(!(Test-Path -LiteralPath (Join-Path $folder '.git'))){return $false}
    $remote=& $git -C $folder remote get-url origin 2>$null
    return ($LASTEXITCODE -eq 0 -and $remote -match '^https://github\.com/misha213123/-liptest(?:\.git)?/?$')
}
function Save-Json($obj,[string]$file){
    $obj | ConvertTo-Json -Compress | Set-Content -LiteralPath $file -Encoding UTF8
}
function Make-Shortcuts {
    $installed=Join-Path $homeDir 'Auto-Clipper.exe'
    if([IO.Path]::GetFullPath($Launcher) -ne [IO.Path]::GetFullPath($installed)){Copy-Item -LiteralPath $Launcher -Destination $installed -Force}
    $shell=New-Object -ComObject WScript.Shell
    $menu=Join-Path ([Environment]::GetFolderPath('Programs')) 'Auto-Clipper'
    New-Item -ItemType Directory -Force -Path $menu | Out-Null
    foreach($item in @(@{Path=(Join-Path ([Environment]::GetFolderPath('Desktop')) 'Auto-Clipper.lnk');Args='--launch'},@{Path=(Join-Path $menu 'Auto-Clipper.lnk');Args='--launch'},@{Path=(Join-Path $menu 'Auto-Clipper - Update and restart.lnk');Args='--update'})){
        $lnk=$shell.CreateShortcut($item.Path);$lnk.TargetPath=$installed;$lnk.Arguments=$item.Args;$lnk.WorkingDirectory=$homeDir;$lnk.Save()
    }
}
function Port-Open {
    $c=New-Object Net.Sockets.TcpClient
    try {$ar=$c.BeginConnect('127.0.0.1',3000,$null,$null);if(!$ar.AsyncWaitHandle.WaitOne(500)){return $false};$c.EndConnect($ar);return $true} catch{return $false} finally{$c.Close()}
}
function Read-Session {
    if(!(Test-Path -LiteralPath $sessionFile)){return $null}
    try{return Get-Content -LiteralPath $sessionFile -Raw | ConvertFrom-Json}catch{return $null}
}
function Desktop-Status($session){
    if(!$session -or !$session.token){return $null}
    try{return Invoke-RestMethod -Uri "$url/api/desktop/status" -Headers @{'X-Auto-Clipper-Desktop'=$session.token} -TimeoutSec 3}catch{return $null}
}
function Open-App {
    $browser=$null
    foreach($p in @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe","$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe","$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe","$env:ProgramFiles\Google\Chrome\Application\chrome.exe","${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe")){
        if(Test-Path -LiteralPath $p){$browser=$p;break}
    }
    if(!$browser){throw 'Microsoft Edge or Google Chrome is needed for the app window.'}
    $profile=Join-Path $homeDir 'BrowserProfile'
    Start-Process -FilePath $browser -ArgumentList @('--app=http://127.0.0.1:3000/film.html',('"--user-data-dir='+$profile+'"'),'--no-first-run') | Out-Null
}
$mutex=New-Object Threading.Mutex($false,'Local\AutoClipperDesktopSetup')
$locked=$false
try {
    $locked=$mutex.WaitOne(0)
    if(!$locked){throw 'Auto-Clipper is already starting or updating.'}
    Write-Host 'Auto-Clipper Desktop - setup and update' -ForegroundColor Cyan
    Refresh-Path
    $git=Require-Exe 'git.exe' 'Git.Git'
    $root=$null
    if(Test-Path -LiteralPath $stateFile){$root=(Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json).root}
    if(!$root){
        $old=Join-Path ([Environment]::GetFolderPath('Desktop')) 'auto-clipper-v2'
        if((Is-Repo $old) -and (Ask "Use your existing Auto-Clipper folder?`n$old`nYour clips, API keys and models stay there.")){$root=$old}
        else{
            if(Ask 'Select another existing Auto-Clipper Git folder? Choose No for a new installation.'){
                $dialog=New-Object System.Windows.Forms.FolderBrowserDialog
                $dialog.Description='Choose the existing Auto-Clipper repository'
                if($dialog.ShowDialog() -ne 'OK'){throw 'Folder selection cancelled.'}
                $root=$dialog.SelectedPath
                if(!(Is-Repo $root)){throw 'This folder is not the expected Auto-Clipper repository.'}
            }else{
                $root=Join-Path $homeDir 'Source'
                if(!(Test-Path -LiteralPath $root)){Git-Run @('clone','--branch','main','--single-branch',$repo,$root)}
            }
        }
        if(!(Is-Repo $root)){throw 'The repository could not be verified.'}
        Save-Json @{root=$root} $stateFile
    }
    if(!(Is-Repo $root)){throw 'Saved repository is missing or origin does not match. No files changed.'}
    if($Mode -eq 'Install'){Make-Shortcuts}
    if(Port-Open){
        $session=Read-Session
        $status=Desktop-Status $session
        if(!$status -or $session.root -ne $root){throw 'Port 3000 is already occupied. Finish any render and close the old Auto-Clipper terminal, then use the desktop shortcut.'}
        if($Mode -ne 'Update'){Open-App;return}
        if($status.busy){throw 'A job is running. Finish all rendering and analysis before updating.'}
        if(!(Ask 'Close the idle local server, download repository updates and restart? Close other Auto-Clipper windows and finish uploads first.')){Open-App;return}
        Invoke-RestMethod -Uri "$url/api/desktop/stop" -Method Post -Headers @{'X-Auto-Clipper-Desktop'=$session.token} -TimeoutSec 5 | Out-Null
        for($n=0;$n -lt 50 -and (Port-Open);$n++){Start-Sleep -Milliseconds 200}
        if(Port-Open){throw 'Server has not stopped; no update applied.'}
    }
    $branch=& $git -C $root branch --show-current
    if($LASTEXITCODE -ne 0 -or $branch -ne 'main'){throw 'Repository is not on main. No files changed.'}
    $dirty=& $git -C $root status --porcelain --untracked-files=no
    if($LASTEXITCODE -ne 0){throw 'Could not check the repository.'}
    if($dirty){Write-Warning 'Tracked local changes detected. Update skipped; no changes overwritten.'}
    else{
        Write-Host 'Checking GitHub main...' -ForegroundColor Cyan
        & $git -C $root pull --ff-only origin main | Out-Host
        if($LASTEXITCODE -ne 0){Write-Warning 'Update unavailable or histories differ. Keeping local version.'}
    }
    $server=Join-Path $root 'webjs\server.js'
    if(!(Test-Path -LiteralPath $server) -or !(Select-String -LiteralPath $server -SimpleMatch '/api/desktop/status' -Quiet)){throw 'Desktop-compatible repository update is required before starting.'}
    $node=Require-Exe 'node.exe' 'OpenJS.NodeJS.LTS'
    $py=Join-Path $root '.venv\Scripts\python.exe'
    if(!(Test-Path -LiteralPath $py)){
        $base=Find-Exe 'py.exe'
        if($base){& $base -3.11 -m venv (Join-Path $root '.venv') | Out-Host}
        else{$base=Require-Exe 'python.exe' 'Python.Python.3.11';& $base -m venv (Join-Path $root '.venv') | Out-Host}
        if($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $py)){throw 'Python virtual environment setup failed.'}
    }
    $req=Join-Path $root 'requirements.txt'
    $hash=(Get-FileHash -LiteralPath $req -Algorithm SHA256).Hash
    $stamp=Join-Path $root '.venv\autoclipper-requirements.sha256'
    if(!(Test-Path -LiteralPath $stamp) -or (Get-Content -LiteralPath $stamp -Raw).Trim() -ne $hash){
        Write-Host 'Checking Python dependencies (existing packages are reused)...' -ForegroundColor Cyan
        & $py -m pip install -r $req | Out-Host
        if($LASTEXITCODE -ne 0){throw 'Python dependency installation failed. See the console output.'}
        Set-Content -LiteralPath $stamp -Value $hash -Encoding ASCII
    }
    if(!(Test-Path -LiteralPath (Join-Path $root 'ffmpeg\ffmpeg.exe'))){$null=Require-Exe 'ffmpeg.exe' 'Gyan.FFmpeg'}
    $config=Join-Path $root 'config.json'
    if(!(Test-Path -LiteralPath $config)){Copy-Item -LiteralPath (Join-Path $root 'config.example.json') -Destination $config}
    $output=Join-Path $root 'output';New-Item -ItemType Directory -Force -Path $output | Out-Null
    $token=[Guid]::NewGuid().ToString('N')+[Guid]::NewGuid().ToString('N')
    $env:CLIPPER_DESKTOP_TOKEN=$token;$env:PORT='3000';$env:CLIPPER_PY=$py
    Save-Json @{token=$token;root=$root} $sessionFile
    $process=Start-Process -FilePath $node -ArgumentList ('"'+$server+'"') -WorkingDirectory (Join-Path $root 'webjs') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $output 'desktop-server.log') -RedirectStandardError (Join-Path $output 'desktop-server-error.log')
    Remove-Item Env:CLIPPER_DESKTOP_TOKEN -ErrorAction SilentlyContinue
    for($n=0;$n -lt 120;$n++){
        if($process.HasExited){throw "Local server stopped. See $output\desktop-server-error.log"}
        if(Desktop-Status (Read-Session)){Open-App;return}
        Start-Sleep -Milliseconds 500
    }
    throw "Local server did not become ready. See $output\desktop-server-error.log"
}catch{
    Write-Host $_.Exception.Message -ForegroundColor Red
    [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message,'Auto-Clipper','OK','Error')
    exit 1
}finally{if($locked){$mutex.ReleaseMutex()};$mutex.Dispose()}
