# 为 dist\FootstepBoost.exe 打 Authenticode 签名（自签名证书，代码签名用途）
# 用法：
#   .\tools\sign.ps1                # 用证书库里已有的 FootstepBoost 证书签名
#   .\tools\sign.ps1 -CreateCert    # 证书不存在时先创建一张（5 年有效）
#   .\tools\sign.ps1 -Exe D:\out\FootstepBoost.exe
param(
    [string]$Exe = "",
    [switch]$CreateCert
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not $Exe) { $Exe = Join-Path $root "dist\FootstepBoost.exe" }
if (-not (Test-Path $Exe)) { throw "找不到待签名的文件: $Exe" }

$subject = "CN=FootstepBoost, O=FootstepBoost Project, C=CN"
$cert = Get-ChildItem Cert:\CurrentUser\My |
    Where-Object { $_.Subject -eq $subject -and $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) } |
    Sort-Object NotAfter -Descending |
    Select-Object -First 1

if (-not $cert -and $CreateCert) {
    Write-Host "创建自签名代码签名证书: $subject"
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $subject `
        -FriendlyName "FootstepBoost 代码签名（自签名）" `
        -KeyUsage DigitalSignature -KeyExportPolicy Exportable `
        -KeyLength 3072 -KeyAlgorithm RSA -HashAlgorithm SHA256 `
        -CertStoreLocation "Cert:\CurrentUser\My" `
        -NotAfter (Get-Date).AddYears(5) `
        -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3")
    $cerPath = Join-Path $root "docs\code-signing.cer"
    Export-Certificate -Cert $cert -FilePath $cerPath -Type CERT | Out-Null
    Write-Host "公钥证书已导出: $cerPath"
}
if (-not $cert) { throw "证书库里没有可用的 FootstepBoost 证书，加 -CreateCert 参数先创建" }

$servers = @("http://timestamp.digicert.com", "http://timestamp.sectigo.com", "http://timestamp.acs.microsoft.com")
$sig = $null
foreach ($server in $servers) {
    try {
        $sig = Set-AuthenticodeSignature -FilePath $Exe -Certificate $cert -TimestampServer $server -HashAlgorithm SHA256
        if ($sig.Status -ne "UnknownError" -or $sig.SignerCertificate) { break }
    } catch {
        Write-Host ("时间戳服务器失败: {0} ({1})" -f $server, $_.Exception.Message)
    }
}
if (-not $sig) { throw "签名失败" }

Write-Host ""
Write-Host "签名者    : $($sig.SignerCertificate.Subject)"
Write-Host "指纹      : $($sig.SignerCertificate.Thumbprint)"
Write-Host "状态      : $($sig.Status)（自签名证书未导入受信任根时显示 UnknownError 属正常）"
Write-Host "时间戳    : $($sig.TimeStamperCertificate.Subject)"
Write-Host ("SHA256    : {0}" -f (Get-FileHash $Exe -Algorithm SHA256).Hash)
Write-Host ("大小      : {0:N1} MB" -f ((Get-Item $Exe).Length / 1MB))
