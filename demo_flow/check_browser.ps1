$ErrorActionPreference='Stop'
$output=Join-Path (Split-Path $PSScriptRoot) 'outputs\rockburst_flow'
$edge='C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
$checks=@(
    @{Name='cases';Url='http://127.0.0.1:8770/?step=2';Pattern='CASE-JP-EAST-2008'},
    @{Name='case-detail';Url='http://127.0.0.1:8770/?step=2&case=CASE-JP-EAST-2008';Pattern='处置后的观测效果'},
    @{Name='knowledge';Url='http://127.0.0.1:8770/?step=3';Pattern='data-fact='},
    @{Name='condition-answer';Url=('http://127.0.0.1:8770/?step=4&category=06&q='+[uri]::EscapeDataString('工程最大埋深约2 km，采用钻爆法，有哪些案例？'));Pattern='条件案例匹配依据'},
    @{Name='answer';Url=('http://127.0.0.1:8770/?step=4&category=01&q='+[uri]::EscapeDataString('岩爆的定义和主要表现是什么？'));Pattern='复核本次证据'},
    @{Name='review';Url='http://127.0.0.1:8770/?step=5';Pattern='选择问答记录'}
)
foreach($check in $checks){
    $profile=Join-Path $output ('browser-'+$check.Name)
    $domPath=Join-Path $output ($check.Name+'-dom.html')
    $png=Join-Path $output ($check.Name+'.png')
    $argsList=@('--headless=new','--disable-gpu','--no-first-run','--disable-extensions','--disable-background-networking','--disable-sync','--window-size=1440,1100','--virtual-time-budget=7000',('--user-data-dir="'+$profile+'"'),('--screenshot="'+$png+'"'),'--dump-dom',$check.Url)
    $proc=Start-Process -FilePath $edge -ArgumentList $argsList -WindowStyle Hidden -RedirectStandardOutput $domPath -RedirectStandardError (Join-Path $output ($check.Name+'-browser.log')) -PassThru
    if(-not $proc.WaitForExit(20000)){Stop-Process -Id $proc.Id;throw ($check.Name+'浏览器检查超时')}
    $dom=Get-Content -LiteralPath $domPath -Raw -Encoding UTF8
    if($dom -notmatch 'data-ready="true"' -or $dom -notmatch $check.Pattern){throw ($check.Name+'页面未完成预期渲染')}
    Write-Output ($check.Name+'：实际浏览器渲染通过')
}
