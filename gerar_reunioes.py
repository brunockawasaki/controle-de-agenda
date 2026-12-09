"""Junta os registros do Artifact e do GitHub no reunioes.json (o arquivo que a pagina do GitHub le e grava).

Dois modos:
  python gerar_reunioes.py <pasta com os .json exportados do Artifact> [para_artifact.json]
      Modo completo: a pasta traz TODAS as reunioes do Artifact (um .json por reuniao).
  python gerar_reunioes.py --delta <delta.json> [para_artifact.json]
      Modo por mudancas: delta.json = {"docs": {id: {campos...}}, "apagar": [ids]} traz so o que mudou no Artifact
      (reunioes novas, alteradas, registros feitos no Artifact e o que foi apagado). O resto vem do reunioes.json.
      Usado pela rotina, que nao consegue exportar o Artifact inteiro para arquivos.

- Cada reuniao tem, no Artifact e no GitHub, os campos da pagina e "atualizadoEm" (quando foi marcada).
  Para cada reuniao vale o registro com "atualizadoEm" MAIS RECENTE.
- Regra de 08/12/2026 (pedido do Bruno): reuniao ja REGISTRADA no GitHub (remarcada, cancelada, realizada...) NAO sai do dia
  em que foi registrada. Se o Artifact ja a moveu para outro dia (o Outlook mudou o dia), o registro fica no dia original
  e nasce uma reuniao nova (prevista) no dia novo, com id novo. Na remarcada, o registro guarda "remarcadaPara".
  O que a rotina precisa aplicar no Artifact sai em para_artifact.json (_acao: criar, atualizar ou dividir).
- Grava reunioes.json ao lado deste script (so campos da pagina; nada de participantes, links ou IDs do Outlook).
"""
import glob
import io
import json
import os
import re
import sys

CAMPOS = ('data', 'inicio', 'fim', 'assunto', 'local', 'organizador', 'status', 'motivo', 'atualizadoEm')
DESTINO = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'reunioes.json')


def limpa(d):
    saida = {k: d.get(k, '') for k in CAMPOS}
    # so em reuniao remarcada: novo dia e horario (AAAA-MM-DD HH:MM); nas demais o campo nem aparece
    if d.get('remarcadaPara'):
        saida['remarcadaPara'] = d['remarcadaPara']
    return saida


def le_artifact(pasta):
    saida, bruto = {}, {}
    arquivos = sorted(glob.glob(os.path.join(pasta, '**', '*.json'), recursive=True))
    # A exportacao do Artifact nao apaga o arquivo de uma reuniao que foi apagada. Arquivo bem mais velho que o
    # mais novo da pasta (mais de 15 minutos) e resto de uma exportacao anterior: nao conta.
    if arquivos:
        corte = max(os.path.getmtime(f) for f in arquivos) - 900
        velhos = [f for f in arquivos if os.path.getmtime(f) < corte]
        if velhos:
            print(len(velhos), 'arquivo(s) velho(s) da exportacao ignorado(s)')
        arquivos = [f for f in arquivos if os.path.getmtime(f) >= corte]
    for f in arquivos:
        with io.open(f, encoding='utf-8') as fh:
            j = json.load(fh)
        d = j['data'] if isinstance(j.get('data'), dict) else j
        if not d.get('data') or not d.get('inicio'):
            continue
        i = os.path.splitext(os.path.basename(f))[0]
        saida[i] = limpa(d)
        bruto[i] = d
    return saida, bruto


def le_delta(arquivo):
    with io.open(arquivo, encoding='utf-8') as fh:
        j = json.load(fh)
    saida, bruto = {}, {}
    for i, d in (j.get('docs') or {}).items():
        if not d.get('data') or not d.get('inicio'):
            continue
        saida[i] = limpa(d)
        bruto[i] = d
    return saida, bruto, list(j.get('apagar') or [])


def le_github():
    if not os.path.exists(DESTINO):
        return {}
    with io.open(DESTINO, encoding='utf-8') as fh:
        atual = json.load(fh)
    return {i: limpa(d) for i, d in atual.items() if isinstance(d, dict)}


def deve_dividir(a, g):
    """True se o GitHub tem um registro e o Artifact (ainda 'prevista') ja levou a reuniao para outro dia."""
    if (g.get('status') or 'prevista') == 'prevista' or (a.get('status') or 'prevista') != 'prevista':
        return False
    if a['data'] != g['data']:
        return True
    # remarcada no mesmo dia, so mudou o horario: o registro fica no horario original
    return g.get('status') == 'remarcada' and (a['inicio'], a['fim']) != (g['inicio'], g['fim'])


def main():
    args = sys.argv[1:]
    desde = ''
    if '--desde' in args:
        k = args.index('--desde')
        desde = args[k + 1]
        args = args[:k] + args[k + 2:]
    delta = bool(args) and args[0] == '--delta'
    if delta:
        args = args[1:]
    if len(args) not in (1, 2):
        sys.exit('Uso: python gerar_reunioes.py <pasta exportada> [para_artifact.json]  ou  --delta <delta.json> [para_artifact.json] [--desde AAAA-MM-DDTHH:MM:SSZ]')
    if delta:
        artifact, bruto, apagar = le_delta(args[0])
        if not artifact and not apagar:
            print('delta vazio: reunioes.json nao foi alterado.')
    else:
        artifact, bruto = le_artifact(args[0])
        apagar = []
        if not artifact:
            sys.exit('Nenhuma reuniao encontrada em ' + args[0] + '; reunioes.json nao foi alterado.')
    github = le_github()

    final, para_artifact, extras = {}, {}, {}
    for i in sorted(set(artifact) | set(github)):
        a, g = artifact.get(i), github.get(i)
        if i in apagar and g and (g.get('status') or 'prevista') == 'prevista':
            continue
        if a and not g:
            final[i] = a
        elif g and not a:
            if not delta:
                # Reuniao que a rotina criou (id comeca com a data) e que sumiu do Artifact foi apagada de proposito
                # (saiu do Outlook). Se ainda esta como prevista, nao volta. As criadas pela pagina (ids "m...") e as ja
                # registradas continuam e sao criadas no Artifact.
                if re.match(r'^\d{8}-', i) and (g.get('status') or 'prevista') == 'prevista':
                    continue
                final[i] = g
                para_artifact[i] = dict(g, _acao='criar')
            else:
                final[i] = g  # no modo por mudancas, o que nao veio no delta fica como esta
        elif deve_dividir(a, g):
            reg = dict(g)
            if reg.get('status') == 'remarcada':
                reg['remarcadaPara'] = a['data'] + ' ' + a['inicio']
            novo_id = i + '-' + a['data'].replace('-', '')
            if a['data'] == g['data']:
                novo_id += '-' + a['inicio'].replace(':', '')
            novo = dict(bruto.get(i, a), status='prevista', motivo='')
            novo.pop('atualizadoEm', None)
            novo.pop('remarcadaPara', None)
            final[i] = reg
            extras[novo_id] = limpa(dict(novo, atualizadoEm=''))
            para_artifact[i] = {'_acao': 'dividir', 'registro': reg, 'novo_id': novo_id, 'novo': novo}
        else:
            # mesma reuniao nos dois lados: vence o registro mais recente
            if (g.get('atualizadoEm') or '') > (a.get('atualizadoEm') or ''):
                final[i] = g
                if any(g[k] != a[k] for k in ('status', 'motivo')):
                    para_artifact[i] = dict(g, _acao='atualizar')
            else:
                final[i] = a
            # Nome, dia, horario e local da reuniao vem sempre do Artifact, que os atualiza a partir do Outlook.
            final[i] = dict(final[i], **{k: a[k] for k in ('data', 'inicio', 'fim', 'local', 'assunto')})
            if a.get('remarcadaPara'):
                final[i]['remarcadaPara'] = a['remarcadaPara']
    for novo_id, novo in extras.items():
        final.setdefault(novo_id, novo)
    if delta and desde:
        # registros feitos na pagina do GitHub desde a ultima vez: a rotina garante que existem no Artifact
        for i, g in github.items():
            if i not in artifact and i not in para_artifact and (g.get('status') or 'prevista') != 'prevista'                     and (g.get('atualizadoEm') or '') > desde:
                para_artifact[i] = dict(g, _acao='garantir')

    with io.open(DESTINO, 'w', encoding='utf-8', newline='') as fh:
        fh.write(json.dumps(final, ensure_ascii=False, indent=1, sort_keys=True) + '\n')
    print(len(final), 'reunioes gravadas em', DESTINO)

    if len(args) == 2:
        with io.open(args[1], 'w', encoding='utf-8', newline='') as fh:
            fh.write(json.dumps(para_artifact, ensure_ascii=False, indent=1, sort_keys=True) + '\n')
        print(len(para_artifact), 'ajustes para aplicar no Artifact ->', args[1])


if __name__ == '__main__':
    main()
