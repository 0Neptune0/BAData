<#
    BAData 一键编译脚本（Nuitka 单文件打包）
    ---------------------------------------------------------------
    - 将已解码数据库快照（或受支持的独立数据表）与公共配置随应用打包
    - 单文件版按构建输入内容隔离运行时解包缓存，无需在编译时清理缓存
    - 运行本脚本即执行编译，产物: build\BAData.exe

    用法（在项目目录的终端里）:
        .\build.ps1                 # 正常编译
        .\build.ps1 -OneFile:$false # 产出文件夹版（onedir，便于调试）
        .\build.ps1 -Jobs 2         # 内存足够时提高 C 编译并发数
        .\build.ps1 -OptimizeC:$true # 恢复 C 优化（可能触发 MSVC C1002）
        .\build.ps1 -CleanBuild     # 清理 Nuitka 中间文件后全量编译
        .\build.ps1 -CompressOneFile:$true # 减小体积，但启动时解压较慢
#>

[CmdletBinding()]
param(
    [bool]$OneFile = $true,
    [ValidateRange(0, 16)]
    [int]$Jobs = 0,
    [ValidateSet('Normal','Release')][string]$Mode,
    [switch]$NoCompilerCache,
    [switch]$PlanOnly,
    [switch]$SkipSmoke,
    [bool]$OptimizeC = $false,
    [switch]$CleanBuild,
    [switch]$PreflightOnly,
    [string]$PythonExecutable,
    [string]$OutputDirectory,
    [switch]$SmokeTest,
    [bool]$CompressOneFile = $false
)

$ErrorActionPreference = "Stop"

function Write-Step($msg) { Write-Host "[*] $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "[+] $msg" -ForegroundColor Green }
function Write-Warn2($msg){ Write-Host "[!] $msg" -ForegroundColor Yellow }

# ---------- 0. 切到脚本所在目录 ----------
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
if ($Mode) { $OneFile = $Mode -eq 'Release' }
$logs = Join-Path $root 'build\logs'
$null = New-Item -ItemType Directory -Path $logs -Force
$log = Join-Path $logs ("build-{0}-{1}.log" -f (Get-Date -Format 'yyyyMMdd-HHmmss-fff'), $PID)
Write-Host "Log: $log"
$null = Start-Transcript -Path $log
$clock = [Diagnostics.Stopwatch]::StartNew()
try {
Write-Step "工作目录: $root"

# ---------- 1. 定位虚拟环境解释器 ----------
$py = if ($PythonExecutable) { (Resolve-Path -LiteralPath $PythonExecutable).ProviderPath } else {
    Join-Path $root '.venv\Scripts\python.exe'
}
if (-not (Test-Path $py)) { throw "未找到虚拟环境解释器: $py（请先创建 .venv 并安装依赖）" }
Write-Step ("解释器: {0}" -f (& $py -c "import sys; print(sys.executable)"))
$pythonVersion = & $py -c "import sys; print(sys.version)"
Write-Step "Python : $pythonVersion"

& $py -B -m tools.diagnostics.check_build_environment
if ($LASTEXITCODE -ne 0) { throw "打包环境与 requirements-windows.txt 不一致" }

Write-Step ("环境检查: {0:N2}s" -f $clock.Elapsed.TotalSeconds)
$clock.Restart()
# ---------- 3. 选择打包输入 ----------
# Use the same table names as the loader; a manifest does not act as an inclusion list.
$tableNamesJson = & $py -B -c "import json; from badata.data.data_manager import FILE_NAMES; print(json.dumps(FILE_NAMES))"
if ($LASTEXITCODE -ne 0) { throw "无法读取游戏数据表名称" }
$tableNames = ConvertFrom-Json -InputObject $tableNamesJson
$payload = @()
$resourceRoot = 'unity_resource_data'
$snapshotRoot = $null
$manifest = "$resourceRoot/database_manifest.json"
if ((Test-Path -LiteralPath $manifest -PathType Leaf) -or
    (Test-Path -LiteralPath "$resourceRoot/active_snapshot.json" -PathType Leaf)) {
    $snapshotRoot = & $py -B -m badata.data.data_snapshot $resourceRoot
    if ($LASTEXITCODE -ne 0) { throw "数据库快照与通用配置校验失败，已停止打包" }
    $snapshotRoot = $snapshotRoot.Substring($root.Length + 1).Replace('\', '/')
    $manifest = "$snapshotRoot/database_manifest.json"
    $database = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
    $tablesDirectory = $database.tables_directory
    if ($tablesDirectory -isnot [string] -or
        $tablesDirectory -notmatch '\A[A-Za-z0-9_-]+(?:[\\/][A-Za-z0-9_-]+)*\z') {
        throw "数据库快照目录无效: $tablesDirectory"
    }
    $tableDir = "$snapshotRoot/" + $tablesDirectory.Replace('\', '/')
    $payload += $manifest
    foreach ($table in $tableNames) {
        $file = "$tableDir/$table"
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            throw "解码快照缺少数据表: $file"
        }
        $payload += $file
    }
    Write-Step "将打包当前已解码数据库: $tableDir"
} else {
    # Match the loader's precedence and take every loose table from the same directory.
    foreach ($tableDir in @('unity_resource_data/tables/', 'unity_resource_data/', 'extracted_unit_data/', '')) {
        $missing = @('Units.json', 'Weapons.json', 'Ammunitions.json' | Where-Object {
            -not (Test-Path -LiteralPath "$tableDir$_" -PathType Leaf)
        })
        if ($missing.Count -eq 0) {
            $payload += @($tableNames | ForEach-Object { "$tableDir$_" } | Where-Object {
                Test-Path -LiteralPath $_ -PathType Leaf
            })
            break
        }
    }
    if ($payload.Count -eq 0) {
        throw "未找到游戏数据表，请先运行 python -m badata.data.database_decoder 或提取资源数据"
    }
}
if ($snapshotRoot) {
    $payload += "$snapshotRoot/unit_common_configs.json"
}
Write-Step ("将打包 {0} 个数据文件" -f $payload.Count)
if ($PreflightOnly) {
    $payload | Write-Output
    return
}

Write-Step ("数据库预检: {0:N2}s" -f $clock.Elapsed.TotalSeconds)
$defaultDir = if ($OneFile) { 'build' } else { 'build\normal' }
$outDir = if ($OutputDirectory) { [IO.Path]::GetFullPath($OutputDirectory) } else { Join-Path $root $defaultDir }
$driver = @('-B','-u','-m','tools.diagnostics.build_driver','--out',$outDir,'--jobs',"$Jobs")
if ($OneFile) { $driver += '--onefile' }
if ($OptimizeC) { $driver += '--optimize' }
if ($CompressOneFile -and $OneFile) { $driver += '--compress' }
if ($CleanBuild) { $driver += '--clean' }
if ($NoCompilerCache) { $driver += '--no-cache' }
if ($PlanOnly) { $driver += '--plan' }
if ($SmokeTest -or -not $SkipSmoke) { $driver += '--smoke' }
if ($snapshotRoot) { $driver += @('--database', $database.raw_sha256) }
foreach ($file in $payload) {
    $target = if ($snapshotRoot -and $file.StartsWith("$snapshotRoot/")) {
        "$resourceRoot/" + $file.Substring($snapshotRoot.Length + 1)
    } else { $file }
    $driver += "$target=$file"
}
$sw = [Diagnostics.Stopwatch]::StartNew()
$previousErrorAction = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    & $py @driver 2>&1 | ForEach-Object { Write-Host $_.ToString() }
    $code = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousErrorAction
    $sw.Stop()
}
if ($code -ne 0) {
    Write-Warn2 ("编译失败，退出码 {0}" -f $code)
    exit $code
}

if ($PlanOnly) { return }
# ---------- 7. 结果 ----------
if ($OneFile) {
    $exe = Join-Path $outDir "BAData.exe"
} else {
    $exe = Join-Path $outDir "main.dist\BAData.exe"
}
Write-Host ""
if (Test-Path $exe) {
    $mb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Ok ("编译完成，用时 {0:N1}s" -f $sw.Elapsed.TotalSeconds)
    Write-Ok ("产物: {0}  ({1} MB)" -f $exe, $mb)

} else {
    Write-Warn2 "编译命令已结束，但未找到产物: $exe"
    exit 1
}
} finally {
    $null = Stop-Transcript
}
