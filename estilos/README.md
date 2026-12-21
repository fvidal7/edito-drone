# Estilos

Cada `.json` desta pasta aparece no campo **Estilo** da aba Gerar vídeo. Escolher um estilo só preenche os campos da
tela; depois dá para mudar qualquer um. **Salvar como meu padrão** grava o que está na tela em
`%APPDATA%\Edito Drone\estilos\meu-padrao.json`, e os voos novos passam a abrir nele. Um estilo seu também pode ficar
nessa pasta: ela não é mexida quando o programa é atualizado.

O que faltar no arquivo vem do padrão. Chave com erro de digitação ou valor fora do limite aparece na tela com o nome
do campo, e os outros estilos continuam valendo. Chaves que começam com `_` são comentários.

| Campo | Valores |
|---|---|
| `titulo`, `descricao` | texto que aparece na tela |
| `duracao` | segundos: `vertical` (9:16, 4:5 e 1:1) de 10 a 180; `horizontal` (YouTube) de 20 a 240 |
| `planos` | `[mais curto, mais longo]` em segundos, de 1 a 8, em `vertical` e `horizontal` |
| `fps` | `"30"`, `"25"` ou `"24"` |
| `conform` | `true`: cada quadro gravado vira um quadro na tela (30 → 24 fica em 0,8x) |
| `camera_lenta` | `true`: takes de 50 fps ou mais entram em câmera lenta |
| `rampa` | `true`: speed ramp nos takes lentos |
| `zoom_lento` | `true`: aproximação leve nos planos quase parados (é o padrão) |
| `trios` | em quantas cenas de um vídeo vertical entram 3 takes juntos (os horizontais antes), de 0 (o padrão) a 4 |
| `ordem` | `"musica"`, `"lugar"` ou `"voo"` |
| `cor` | `look` (nome do arquivo em [looks](../looks/README.md) ou de um look seu, ou `neutro`, `natural`, `quente`, `dramatico`), `intensidade` (0 a 2), `lut` (nome do `.cube`, sem a extensão; vazio = nenhuma) e `lut_intensidade` (0 a 1) |
| `modelo_titulo` | `"aviao"`, `"minimo"`, `"cinema"` ou `"legenda"` |
