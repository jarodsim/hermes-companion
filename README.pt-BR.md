<img src="plasmoid/contents/icons/io.github.jarodsim.hermescompanion.svg" alt="Logo: um balão de conversa com asa" width="112" align="right">

# Hermes Companion

[English](README.md) · [KDE Store](https://www.opendesktop.org/p/2385557/) · [Versões](https://github.com/jarodsim/hermes-companion/releases)

Widget nativo para o KDE Plasma 6 que acompanha uma instância remota do
[Hermes Agent](https://github.com/NousResearch/hermes-agent) e conversa com ela, sem abrir o
navegador nem o terminal.

É um projeto independente, sem vínculo com a Nous Research nem com o KDE.

| Área de trabalho | Conversa | Anexos | Privacidade | Configuração |
|---|---|---|---|---|
| ![Resumo](docs/img/pt_BR/overview-dark.png) | ![Conversa](docs/img/pt_BR/chat-dark.png) | ![Anexos](docs/img/pt_BR/attachments-dark.png) | ![Modo de privacidade](docs/img/pt_BR/privacy-dark.png) | ![Configuração](docs/img/pt_BR/settings-light.png) |

*Imagens feitas com o servidor simulado.*

- **No painel**: um ícone com emblema quando há problema, trabalho em andamento ou uma pergunta sua a
  responder. O botão do meio abre o dashboard.
- **Resumo**: Gateway, canais, memória (Hindsight), tarefas em execução, próximos agendamentos.
- **Conversa**: envio, resposta em tempo real, ferramenta em uso, interrupção, aprovações e perguntas.
- **Modelo**: mostra o modelo em uso e o padrão do servidor, e troca só o da conversa; veja [abaixo](#modelo).
- **Anexos e contexto**: arquivos, imagens e texto copiado junto da mensagem; veja [abaixo](#anexos-e-contexto).
- **Busca nas sessões**: acha uma conversa antiga pelo texto, pelo título ou pelo identificador.
- **KRunner**: `hermes sua pergunta` no Alt+Espaço, com a resposta por notificação; veja [abaixo](#krunner).
- **Sessões, Agendamentos, Uso e Atividade**: sessões recentes, resultado de cada execução, tokens e
  custo por dia e por modelo, histórico.
- **Notificações do KDE**: queda e volta, agendamentos, respostas e pedidos de aprovação.
- **Modo de privacidade**: oculta os dados ao gravar ou compartilhar a tela; veja [abaixo](#modo-de-privacidade).

O que o Hermes não permite, ou que ficou de fora de propósito, está em
[docs/LIMITATIONS.md](docs/LIMITATIONS.md) (em inglês, como os demais documentos).

## Instalar

O projeto tem duas partes: o widget e um pequeno serviço auxiliar, que fala com o Hermes. **As duas são necessárias**, e o
script instala ambas, só para o seu usuário.

Requisitos: Plasma 6, Python 3.11 ou mais novo e três pacotes. No Kubuntu, no KDE neon e no Debian:

```bash
sudo apt install python3-dbus python3-gi python3-websockets
```

Em outras distribuições os nomes variam. O `websockets` precisa ser da versão 13 ou mais nova. Testado só no Kubuntu 26.04.

Depois, **sem sudo**:

```bash
git clone https://github.com/jarodsim/hermes-companion.git
cd hermes-companion
./scripts/install.sh
```

Clique com o botão direito no painel, escolha *Adicionar ou gerenciar widgets* e procure por
"Hermes Companion".

| Tarefa | Comando |
|---|---|
| Atualizar (mantém configuração e login) | `./scripts/update.sh` |
| Remover | `./scripts/uninstall.sh` |
| Remover e apagar login, configuração e cache | `./scripts/uninstall.sh --purge` |
| Gerar os pacotes em `dist/` | `./scripts/package.sh` |

A [KDE Store](https://www.opendesktop.org/p/2385557/) e o arquivo `.plasmoid` contêm só a interface: rode também o
script acima. Sem o serviço auxiliar, o widget mostra "O serviço auxiliar não respondeu".

## Configurar

1. Em *Configurar… > Conexão*, informe o endereço que você usa no navegador para abrir o dashboard,
   por exemplo `http://100.x.y.z:9119`, e aplique.
2. Clique em **Entrar pelo navegador** e faça o login na página do Hermes. O widget nunca vê a senha.

Em *Atualização e avisos* ficam os intervalos, o período das estatísticas e as notificações. As opções
valem para todas as instâncias do widget e ficam em `~/.config/hermes-companion/config.json`.

## Anexos e contexto

| Para incluir | Faça |
|---|---|
| Arquivos | Clique no clipe, ou arraste-os até a conversa ou até o ícone no painel |
| Uma imagem copiada (captura de tela, navegador) | Ctrl+V no campo de mensagem |
| Arquivos copiados no Dolphin | Ctrl+V no campo de mensagem |
| Texto copiado, como contexto | Botão da prancheta, ao lado do clipe. Ctrl+V continua colando o texto no campo |

- **Nada sai do computador antes de você enviar a mensagem.** Até lá, cada item pode ser removido.
- Limites: 10 itens por mensagem, 25 MB por imagem, 16 MB por outro arquivo ou por imagem colada e 50.000
  caracteres por texto copiado.
- Durante o envio há progresso e **Cancelar envio**. Se algo falhar, o texto e os anexos continuam no widget.
- O Hermes recebe o nome do arquivo, nunca a pasta em que ele está.
- Um aviso aparece quando algo parece conter senhas ou chaves. **É uma ajuda, não uma garantia**: confira antes.
- Os arquivos ficam guardados no servidor do Hermes; veja [por quanto tempo](docs/LIMITATIONS.md#attachments).

## Modelo

![Seletor de modelo](docs/img/pt_BR/model-dark.png)

Acima do campo de mensagem ficam o modelo da conversa e, se for outro, o padrão do servidor. Clique no nome para
trocar: a lista vem do Hermes, por provedor, com busca. Preço e contexto só aparecem quando ele os informa.

- **A troca vale só para a conversa aberta**, inclusive ao reabri-la. Conversas novas, canais como o Telegram e
  agendamentos continuam no padrão do servidor, que se muda no dashboard.
- **Trocar não chama o modelo.** O nome só muda na tela depois que o Hermes confirma.
- Se o modelo for caro ou usar seus dados para treino, o Hermes pede uma confirmação. O aviso dele aparece inteiro, e nada
  muda sem o seu clique em **Usar mesmo assim**.
- Durante uma resposta a troca é recusada: espere ou interrompa. Conversas somente leitura mostram o modelo, sem trocá-lo.
- `hermes sua pergunta`, no KRunner, abre uma conversa nova, no modelo padrão. **Continuar "…"** usa o modelo da conversa.

## KRunner

![KRunner com uma pergunta ao Hermes](docs/img/pt_BR/krunner-dark.png)

| Digite no Alt+Espaço | O que acontece ao escolher o item |
|---|---|
| `hermes sua pergunta` | **Conversa nova** envia a pergunta. **Continuar "…"** a envia na conversa aberta no widget |
| `hermes sessões texto` | Lista as conversas encontradas e abre a escolhida no widget. `hermes sessions texto` também vale |

- **Digitar não envia nada**: a pergunta só sai quando você escolhe o item.
- A resposta sempre vira notificação, com o widget aberto, fechado ou fora do painel. Com o widget no painel,
  **Abrir conversa** mostra a resposta inteira.
- Uma resposta em andamento nunca é interrompida: a pergunta nova corre à parte e aparece em *Sessões*.
- Sem login ou sem conexão nada é enviado, e a pergunta volta numa notificação.
- O KRunner guarda no histórico dele o que você digita. Para não guardar, comece com um espaço.
- Para desligar: *Configurações do Sistema > Pesquisa do Plasma*, plugin "Hermes Companion".

## Modo de privacidade

Oculta conversas, tarefas, sessões, uso e dados da conta, e torna genéricas as notificações. O Hermes
continua trabalhando, e tudo reaparece ao desligar.

- **Ligar e desligar**: o botão no alto do widget, o menu do botão direito ou **Meta+Shift+H** em qualquer
  lugar. Para mudar o atalho: *Configurações do Sistema > Atalhos > Hermes Companion*.
- **Sozinho**: no Wayland, o widget percebe a maioria das gravações e dos compartilhamentos de tela e liga
  o modo. Para ver os dados durante um deles, clique em **Mostrar mesmo assim**.
- **O que continua à mostra**: escolha em *Configurar… > Privacidade*. De início, só o estado da conexão.

> **A detecção automática é uma ajuda, não uma garantia.** Ela não percebe capturas estáticas (tecla
> Print), alguns gravadores nem nada no X11. Antes de gravar ou compartilhar, ligue o modo à mão. Os
> limites e os testes estão em [docs/LIMITATIONS.md](docs/LIMITATIONS.md#privacy-mode).

## Segurança

- **Nada mais precisa ser aberto no servidor**: o widget usa a mesma porta do dashboard. Mantenha-a acessível só
  pelo Tailscale; veja [como conferir](#conferir-a-exposição-do-servidor).
- `http://` só é aceito para endereços privados ou do Tailscale. Para os demais, exige `https://`.
- O token de renovação do login fica no **KWallet**. O de acesso fica só na memória. Sem KWallet, nada é
  gravado e o login é pedido de novo quando o serviço reinicia.
- O serviço não abre portas. A exceção é um receptor em `127.0.0.1` durante o login, por até 5 minutos.
- O cache (`~/.cache/hermes-companion`, só seu usuário lê) guarda títulos de sessões e agendamentos, para
  mostrar os últimos dados sem conexão. As mensagens e os resultados da busca não vão para o cache, e *Sair* apaga o que foi lido.
- **Anexos**: o serviço só aceita arquivos comuns deste computador, e lê a área de transferência só quando você cola
  ou clica no botão. Conteúdo, caminho e texto copiado não vão para o cache nem para o registro.
- Imagens e HTML em respostas não são carregados: revelariam seu endereço IP a terceiros.
- **Modelos**: chaves, endereços de provedores e consumo de contas que o Hermes devolve com a lista não saem do serviço.
- **Monitorar, buscar e trocar de modelo não chamam o modelo.** Só enviar uma mensagem gera um turno, e um envio repetido depois de
  uma queda de rede não é executado duas vezes.

## Arquitetura

```
 plasmashell                         systemd --user                      servidor
┌───────────────────────┐  D-Bus   ┌──────────────────────────┐  HTTP   ┌──────────────────┐
│ páginas QML           │  (JSON)  │ engine: quando ler, erros │ ──────▶ │ Hermes           │
│   └ HermesClient.qml  │ ◀──────▶ │ chat, notify, auth        │  WS     │ API do dashboard │
└───────────────────────┘          │ hermes, ws, net │ wallet  │ ◀─────▶ │ (porta 9119)     │
                                   └──────────────────────────┘ eventos └──────────────────┘
```

| Pasta | Conteúdo |
|---|---|
| `plasmoid/` | Interface. Só `HermesClient.qml` conhece o serviço; nenhuma página conhece o Hermes |
| `daemon/hermes_companion/` | Integração: `net` e `hermes` (HTTP), `ws` (eventos), `auth`, `wallet`, `engine` (agenda, backoff, cache), `chat`, `attach` (o que pode ser anexado) e `delivery` (o envio), `runner` (KRunner), `notify`, `privacy` (o que ocultar), `capture` (detecção), `shortcut` (atalho global), `i18n`, `service` (D-Bus) |
| `po/` | Traduções |
| `mock/` | Hermes simulado |
| `packaging/`, `scripts/` | Unidade systemd, ativação D-Bus, instalação, testes e versões |
| `docs/` | [Decisões](docs/DECISIONS.md), [API do Hermes](docs/HERMES-API.md), [limitações](docs/LIMITATIONS.md) |

O serviço auxiliar existe porque o QML do Plasma não traz cliente WebSocket, porque várias instâncias do
widget precisam dividir um login e não repetir avisos, e para manter a rede fora do `plasmashell`. O
D-Bus o inicia quando o widget aparece, ou quando você digita `hermes` e um texto no KRunner, e ele encerra
2 minutos depois do último uso, a menos que uma pergunta do KRunner ainda espere resposta. Medido em
repouso, com o servidor simulado: 39 MB de memória e menos de 0,1% de CPU,
mais 6 MB do `pw-dump`, que percebe as capturas de tela e só trabalha quando algo muda no PipeWire.

O Hermes avisa pelo WebSocket quando sessões, agendamentos ou canais mudam, e só a parte afetada é
relida. Os anexos são enviados aos pedaços: mandar um arquivo de 25 MB não aumenta a memória do serviço. Colar uma
imagem de 16 MB a leva a 88 MB por um instante. A leitura periódica cobre o que não gera evento. Falhas seguidas aumentam a espera de 5 segundos
até 5 minutos.

## Solução de problemas

O registro do serviço costuma mostrar a causa:

```bash
journalctl --user -u hermes-companion -n 50
```

| Sintoma | O que fazer |
|---|---|
| "O serviço auxiliar não respondeu" | Rode `./scripts/install.sh` de novo e veja o registro acima |
| "Hermes inacessível" | Confira `tailscale status` e se o dashboard abre no navegador pelo mesmo endereço |
| "Verifique o endereço" | O endereço é público e usa `http://`. Use o do Tailscale ou `https://` |
| O login não volta para o widget | O navegador precisa rodar neste computador, pois a página devolve o login a `127.0.0.1` |
| O login é pedido a cada reinício | O KWallet está desativado ou não foi destravado. Veja *Configurações do Sistema > KWallet* |
| "Conectado, sem tempo real" | O WebSocket falhou, por exemplo por um proxy sem suporte. A leitura periódica continua; enviar mensagens, não |
| Muitas tentativas de login recusadas | O Hermes limita a 10 por minuto. Aguarde um minuto |
| A interface não mudou após atualizar | `systemctl --user restart plasma-plasmashell.service` |
| "Gravações de tela não serão percebidas" | No X11 não há como. No Wayland, confira `systemctl --user status pipewire` e se o pacote `pipewire-bin` está instalado |
| O atalho de privacidade não responde | Outra ação pode usar a mesma tecla. Escolha outra em *Configurações do Sistema > Atalhos* |
| O modo de privacidade liga sem gravação | Algum programa mantém a captura aberta, como a janela do Spectacle. O widget mostra o nome dele |
| O KRunner não mostra o Hermes | Saia da sessão e entre de novo. Confira se o plugin está ligado em *Configurações do Sistema > Pesquisa do Plasma* |
| A interface está no idioma errado | Saia da sessão e entre de novo depois de trocar o idioma em *Configurações do Sistema* |
| Custo "n/d" | O Hermes não conhece o preço daquele modelo |

### Conferir a exposição do servidor

O dashboard deve responder pelo Tailscale e **não** pelo IP público. De uma rede fora do Tailscale (por
exemplo, o celular no 4G com o Tailscale desligado), abra `http://IP-PÚBLICO:9119`: não deve carregar. Se
carregar, bloqueie a porta no firewall do provedor.

## Contribuir

Testes, traduções e como uma versão é publicada: [CONTRIBUTING.md](CONTRIBUTING.md) (em inglês).

## Licença

[MIT](LICENSE)
