# RADIUS VLAN Rebalancer

## What This Is

Um sistema backend de balanceamento inteligente de usuarios entre VLANs para o daloRADIUS, projetado para eventos de grande escala (10.000+ usuarios simultaneos). Integra diretamente com o banco MySQL do FreeRADIUS para distribuir usuarios automaticamente, controlar banda e garantir estabilidade de conexao em feiras.

## Core Value

Distribuicao automatica e inteligente de usuarios entre VLANs para que nenhuma sature, mantendo conexao estavel e navegacao fluida para 10.000+ usuarios simultaneos.

## Requirements

### Validated

(None yet — ship to validate)

### Active

- [ ] Balanceamento inteligente de usuarios entre 16+ VLANs na conexao
- [ ] Algoritmo considera uso de banda e latencia/qualidade por VLAN
- [ ] Limites configuraveis por VLAN (capacidade, banda, thresholds)
- [ ] Rate limiting por usuario (download/upload)
- [ ] Rate limiting por VLAN (limite total dividido entre usuarios)
- [ ] Hook no FreeRADIUS para alocacao na autenticacao
- [ ] Servico de monitoramento continuo das VLANs
- [ ] Rebalanceamento forcado apenas em situacoes criticas (minimizando disrupcao)
- [ ] Integracao direta via MySQL com banco do daloRADIUS/FreeRADIUS
- [ ] Arquivo de configuracao para VLANs, regras e limites

### Out of Scope

- Dashboard/interface web — foco puro no backend automatico
- App mobile — nao aplicavel
- Integracao via API REST do daloRADIUS — acesso direto ao MySQL e mais eficiente
- Gerenciamento de cadastro de usuarios — responsabilidade do daloRADIUS existente

## Context

- daloRADIUS ja esta rodando e funcional com VLANs criadas
- A distribuicao de usuarios entre VLANs e manual hoje
- Problema principal: VLANs saturam causando lentidao, quedas e dificuldade de conexao
- Ambiente de feira com picos de 10.000+ usuarios simultaneos
- 16+ VLANs disponíveis na infraestrutura
- FreeRADIUS e o backend RADIUS, daloRADIUS e a interface de gestao
- Banco de dados MySQL e o ponto central de integracao

## Constraints

- **Infraestrutura**: Deve funcionar com o daloRADIUS/FreeRADIUS existente sem modificar o sistema base
- **Escala**: Deve suportar 10.000+ usuarios simultaneos sem degradacao
- **Disponibilidade**: Sistema critico durante evento — nao pode falhar ou causar disrupcao
- **Integracao**: Acesso via MySQL ao banco do FreeRADIUS (tabelas radcheck, radreply, radusergroup, radacct)
- **Impacto minimo**: Rebalanceamento ao vivo so em emergencia — prioridade e alocacao inteligente na conexao

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Backend puro sem dashboard | Foco em confiabilidade e automacao, sem overhead de UI | — Pending |
| Integracao via MySQL direto | Mais eficiente que API, acesso direto as tabelas RADIUS | — Pending |
| Hook + servico combinado | Hook garante alocacao na conexao, servico monitora saude | — Pending |
| Rebalance ao vivo apenas critico | Mover usuario conectado causa disrupcao, evitar exceto emergencia | — Pending |

---
*Last updated: 2026-02-24 after initialization*
