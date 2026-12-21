# Looks

Cada `.json` desta pasta é um look da galeria da aba **Cor**. Os que você cria na tela ficam em
`%APPDATA%\Edito Drone\looks`, que não é mexida quando o programa é atualizado, e valem para todos os voos.

O arquivo guarda a receita, não a LUT: o programa monta a LUT 3D (33 pontos por canal) na hora, e o render, a prévia ao
vivo, a galeria e o `.cube` exportado saem da mesma conta (`dronetools/looks.py`).

```json
{
  "titulo": "Fogo no céu",
  "descricao": "pôr do sol laranja e vermelho, sombras roxas",
  "grupo": "exagerado",
  "receita": {
    "contraste": 45, "temperatura": 40, "vibracao": 55, "vinheta": 30,
    "cores": {"azul": {"matiz": 25, "luz": -20}},
    "tom_sombras": {"matiz": 275, "forca": 45}
  }
}
```

| Campo | Valores |
|---|---|
| `grupo` | `"suave"` ou `"exagerado"` (só nesta pasta; os seus aparecem em **Meus looks**) |
| `exposicao`, `contraste`, `altas`, `sombras`, `pretos` | luz, de -100 a 100. `pretos` positivo desbota como filme; negativo afunda |
| `temperatura`, `matiz`, `saturacao`, `vibracao` | cor geral, de -100 a 100. `temperatura` positiva esquenta; `matiz` positivo vai para o magenta |
| `cores` | por cor (`vermelho`, `laranja`, `amarelo`, `verde`, `ciano`, `azul`, `roxo`, `magenta`): `matiz` (para que cor ela vira; 100 = o oposto), `saturacao` e `luz`, de -100 a 100 |
| `tom_sombras`, `tom_altas` | tinta nas sombras e nas partes claras: `matiz` de 0 a 360 (0 vermelho, 120 verde, 240 azul) e `forca` de 0 a 100 |
| `vinheta` | escurecer as bordas, de 0 a 100. Não vai no `.cube`: uma LUT só guarda cor |

O que faltar vale 0. A ordem da galeria está em `_ordem.json`. Arquivo com erro aparece na galeria com o motivo, e os
outros continuam valendo.
