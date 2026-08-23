# Arquitetura do display

## Visao geral

O computador decide o conteudo e o Pico apenas recebe, prioriza mensagens
locais do teclado e desenha no LCD 16x2.

```text
Mako -----------+
Spotify/MPRIS --+--> notification_bridge.py --> USB CDC --> code.py --> LCD
Omarchy clima --+
Relogio local --+
```

O servico de usuario `teclado3-notifications.service` mantem a ponte ativa na
sessao grafica. O firmware nao acessa rede nem conhece Mako, Spotify ou
Omarchy.

## Prioridade da tela

1. Troca de layer: mensagem local protegida por 2,5 segundos.
2. Notificacao do Mako: tem prioridade no host por 5 segundos.
3. Spotify: status, musica e artista enquanto o player MPRIS existe.
4. Tela ociosa: hora/data e clima fornecido por `omarchy weather status`.

Uma mensagem USB recebida durante a exibicao de layer e confirmada e guardada,
mas so aparece depois que os 2,5 segundos terminam. Textos maiores que 16
caracteres rolam uma vez e param na ultima janela.

## Protocolo USB

O `boot.py` habilita dois canais CDC: console e dados. A ponte procura o canal
de dados pelo identificador persistente `/dev/serial/by-id/*-if02`.

Cada atualizacao usa uma linha ASCII:

```text
titulo<TAB>corpo<NEWLINE>
```

A ponte remove HTML e caracteres nao ASCII, afirma DTR, descarta respostas
antigas, envia a linha e aguarda `OK\n` por ate um segundo. O firmware acumula
bytes ate `\n`, interpreta e guarda as duas linhas e so entao confirma. Sem uma
mensagem local protegida, ele tambem desenha imediatamente; caso contrario,
desenha quando a protecao terminar.

## Fontes e frequencias

| Fonte | Consulta | Frequencia |
| --- | --- | --- |
| Notificacoes | `makoctl list -j` | 250 ms |
| Spotify | `playerctl --player=spotify` | 1 s |
| Clima | `omarchy weather status` | 15 min |
| Relogio | Hora local do computador | Ao mudar o minuto |

Somente a notificacao ativa mais recente do Mako e considerada. Isso inclui
notificacoes de navegador que chegam ao Mako, mas uma rajada pode fazer o LCD
mostrar apenas a mais nova.

Se o Spotify fechar, a ponte volta ao relogio. Se a consulta de clima falhar,
ela preserva o ultimo valor valido ou mostra `Sem previsao`. O servico reinicia
automaticamente se o processo terminar com erro.

## Operacao

```sh
systemctl --user status teclado3-notifications.service
systemctl --user restart teclado3-notifications.service
python host/notification_bridge.py --once --dry-run
notify-send "Teste" "Mensagem para o LCD"
```

Ao atualizar o firmware, pare a ponte, grave os arquivos, execute `sync`,
desmonte `CIRCUITPY` e somente depois reinicie o Pico. Isso evita escrita
concorrente e reduz o risco de corromper o FAT.
