$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'install.ps1'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw '설치 스크립트 문법 검사 실패' }

# 추천 표와 선택 함수만 가져옵니다. 설치 본문과 다운로드는 실행하지 않습니다.
$table = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.AssignmentStatementAst] -and
        $node.Left.Extent.Text -eq '$RecommendedModels'
}, $false)
$selector = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Select-RecommendedModel'
}, $false)
. ([scriptblock]::Create($table.Extent.Text + [Environment]::NewLine + $selector.Extent.Text))

foreach ($case in @(
    @{ Ram = 7; Vram = 0; Stem = 'Qwen3-1.7B-Q8_0' }
    @{ Ram = 8; Vram = 8; Stem = 'Qwen3-1.7B-Q8_0' }
    @{ Ram = 16; Vram = 0; Stem = 'Qwen3-4B-Instruct-2507-Q4_K_M' }
    @{ Ram = 23; Vram = 8; Stem = 'Qwen3-4B-Instruct-2507-Q4_K_M' }
    @{ Ram = 24; Vram = 7; Stem = 'Qwen3-4B-Instruct-2507-Q4_K_M' }
    @{ Ram = 24; Vram = 8; Stem = 'Qwen3-30B-A3B-Q4_K_M' }
)) {
    if ((Select-RecommendedModel $case.Ram $case.Vram).Stem -cne $case.Stem) {
        throw "모델 추천 검사 실패 (RAM $($case.Ram), VRAM $($case.Vram))"
    }
}
Write-Host '추천 모델 선택 6건 통과'
