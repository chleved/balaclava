$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

if (-not [Environment]::Is64BitOperatingSystem) {
    throw 'Visure setup requires 64-bit Windows.'
}

$projectDirectory = Split-Path -Parent $PSScriptRoot
$pythonVersion = '3.12.10'
$managedPythonDirectory = Join-Path $env:LOCALAPPDATA 'Programs\Visure\Python312'
$managedPython = Join-Path $managedPythonDirectory 'python.exe'
$venvPython = Join-Path $projectDirectory '.venv\Scripts\python.exe'

function Test-VisurePython([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return $false
    }
    $build = & $Path -c 'import platform, sys; print(platform.python_version(), sys.maxsize.bit_length() + 1)'
    return ($LASTEXITCODE -eq 0 -and $build -eq "$pythonVersion 64")
}

function Invoke-VerifiedInstaller(
    [string] $Url,
    [string] $Publisher,
    [string[]] $InstallerArguments,
    [int[]] $SuccessCodes
) {
    $installer = Join-Path ([IO.Path]::GetTempPath()) "visure-$([guid]::NewGuid()).exe"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $installer
        $signature = Get-AuthenticodeSignature -LiteralPath $installer
        if ($signature.Status -ne 'Valid' -or
            $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -ne $Publisher) {
            throw "Could not verify the installer signed by $Publisher."
        }
        $process = Start-Process -FilePath $installer -ArgumentList $InstallerArguments -Wait -PassThru -WindowStyle Hidden
        if ($process.ExitCode -notin $SuccessCodes) {
            throw "$Publisher installer exited with code $($process.ExitCode)."
        }
        if ($process.ExitCode -in 1641, 3010) {
            Write-Warning 'Windows may need to restart before running Visure.'
        }
    }
    finally {
        if (Test-Path -LiteralPath $installer) {
            Remove-Item -LiteralPath $installer
        }
    }
}

$vcRuntime = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64' -ErrorAction SilentlyContinue
if ($null -eq $vcRuntime -or $vcRuntime.Installed -ne 1 -or $vcRuntime.Minor -lt 29) {
    Write-Host 'Installing Microsoft Visual C++ Redistributable (x64).'
    Invoke-VerifiedInstaller -Url 'https://aka.ms/vc14/vc_redist.x64.exe' -Publisher 'Microsoft Corporation' -InstallerArguments @('/install', '/quiet', '/norestart') -SuccessCodes @(0, 1641, 3010, 1638)
}

if (-not (Test-VisurePython $venvPython)) {
    $python = $managedPython
    if (-not (Test-VisurePython $python)) {
        $existingPython = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $existingPython -and $existingPython.Source -notlike '*\Microsoft\WindowsApps\*' -and
            (Test-VisurePython $existingPython.Source)) {
            $python = $existingPython.Source
        }
        else {
            Write-Host "Installing Python $pythonVersion."
            Invoke-VerifiedInstaller -Url "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-amd64.exe" -Publisher 'Python Software Foundation' -InstallerArguments @('/quiet', 'InstallAllUsers=0', "TargetDir=`"$managedPythonDirectory`"", 'Include_launcher=0', 'Include_pip=1') -SuccessCodes @(0)
            if (-not (Test-VisurePython $python)) {
                throw "Python $pythonVersion could not be found at $python after installation."
            }
        }
    }

    & $python -m venv (Split-Path -Parent (Split-Path -Parent $venvPython))
    if ($LASTEXITCODE -ne 0) {
        throw 'Creating the Visure virtual environment failed.'
    }
}

& $venvPython -m pip install --editable $projectDirectory
if ($LASTEXITCODE -ne 0) {
    throw 'Installing Visure dependencies failed.'
}

Write-Host "Visure setup complete. From the project folder run .\.venv\Scripts\python.exe -m visure"
