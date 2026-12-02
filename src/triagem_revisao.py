from __future__ import annotations

"""Fichas e painel offline; NAO cria, modifica ou consulta anuncios via API."""
import csv
import html
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

SRC = Path(__file__).resolve().parent
PROJETO = SRC.parent


def _obj(obj):
    return obj if isinstance(obj, dict) else {}


def criar_ficha(caminho_anuncio: Path, pasta_id: str, nome: str, sku: str, motivo: str) -> Path:
    doc = _obj(json.loads(Path(caminho_anuncio).read_text(encoding='utf-8')))
    anuncio = _obj(doc.get('anuncio'))
    preco = _obj(doc.get('precificacao'))
    identificacao = _obj(doc.get('identificacao'))
    descricao = str(anuncio.get('descricao') or '')
    dados = {
        'status': 'RASCUNHO_LOCAL_NAO_PUBLICADO',
        'criado_em': datetime.now().astimezone().isoformat(),
        'drive_folder_id': pasta_id, 'pasta_original': nome, 'sku': sku,
        'link_pasta_drive': f'https://drive.google.com/drive/u/0/folders/{quote(pasta_id)}',
        'titulo_preparado': anuncio.get('titulo'),
        'categoria': anuncio.get('categoria'), 'category_id': anuncio.get('category_id'),
        'preco_sugerido_nao_verificado': anuncio.get('preco'),
        'origem_preco': preco.get('origem_preco'),
        'comparaveis_conferidos_api': preco.get('comparaveis_verificados_api', 0),
        'preco_exige_revisao': preco.get('revisao_preco_obrigatoria', True),
        'motivos_precificacao': preco.get('motivos_revisao_preco') or [],
        'motivo_bloqueio': motivo,
        'marca_identificada': identificacao.get('marca'),
        'oem': identificacao.get('codigo_oem'),
        'confianca_oem': identificacao.get('confianca_leitura_oem'),
        'descricao_preparada': descricao,
        'anuncio_json': str(caminho_anuncio),
        'observacao': 'NAO ha anuncio pausado confirmado; confira eventual item_id e status na conta antes de repetir.',
    }
    saida = Path(caminho_anuncio).parent / 'FICHA_REVISAO.json'
    saida.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding='utf-8')
    return saida


def painel(base: Path = PROJETO) -> tuple[Path, Path, int]:
    origem = base / 'src' / 'drive_processados.json'
    if not origem.is_file():
        raise FileNotFoundError(f'Controle de pastas nao encontrado: {origem}')
    estado = _obj(json.loads(origem.read_text(encoding='utf-8')))
    linhas = []
    for pasta_id, reg in _obj(estado.get('pastas')).items():
        reg = _obj(reg)
        if reg.get('status') not in {'REVISAO_MANUAL', 'STATUS_INCERTO', 'REPROCESSAR_DEPOIS', 'ERRO'}:
            continue
        ficha = Path(reg.get('ficha_revisao') or 'NAO_EXISTE')
        f = {}
        if ficha.is_file():
            try: f = _obj(json.loads(ficha.read_text(encoding='utf-8')))
            except (OSError, ValueError): pass
        linhas.append({
            'pasta': reg.get('nome') or pasta_id,
            'status': reg.get('status'),
            'sku': reg.get('sku') or f.get('sku') or '',
            'titulo': f.get('titulo_preparado') or reg.get('nome_peca') or '',
            'categoria': f.get('categoria') or '',
            'category_id': f.get('category_id') or '',
            'preco_indicativo': f.get('preco_sugerido_nao_verificado'),
            'origem_preco': f.get('origem_preco') or '',
            'motivo': str(reg.get('erro') or ''),
            'drive': f'https://drive.google.com/drive/u/0/folders/{quote(str(pasta_id))}',
            'anuncio_json': str(reg.get('anuncio_json') or f.get('anuncio_json') or ''),
            'ficha': str(ficha) if ficha.is_file() else '',
            'item_id': reg.get('item_id') or '',
        })
    pasta_saida = base / 'revisao_pendencias'
    pasta_saida.mkdir(parents=True, exist_ok=True)
    csv_path = pasta_saida / 'pendencias.csv'
    campos = ['pasta', 'status', 'sku', 'titulo', 'categoria', 'category_id',
              'preco_indicativo', 'origem_preco', 'motivo', 'drive',
              'anuncio_json', 'ficha', 'item_id']
    with csv_path.open('w', encoding='utf-8-sig', newline='') as arq:
        writer = csv.DictWriter(arq, fieldnames=campos, delimiter=';')
        writer.writeheader(); writer.writerows(linhas)
    path = pasta_saida / 'ABRIR_PAINEL_REVISAO.html'
    cab = '<!doctype html><html lang="pt-br"><meta charset="utf-8"><title>Revisao de pecas</title><style>body{font:16px system-ui;margin:2rem;max-width:1500px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #aaa;padding:8px;vertical-align:top}th{background:#eef}tr:nth-child(even){background:#f7f7f7}a{color:#0759b1}small{color:#333}</style><h1>Pecas para revisao</h1><p><strong>Nenhum registro nesta pagina equivale a anuncio pausado no ML.</strong> Itens com STATUS_INCERTO podem existir: confira o ML antes de qualquer novo POST.</p><table><thead><tr>'
    cab += ''.join(f'<th>{html.escape(k)}</th>' for k in ['Pasta', 'Situacao', 'SKU', 'Peca', 'Categoria', 'Preco indicativo', 'Motivo', 'Drive', 'Arquivos locais', 'Item ML'])
    cab += '</tr></thead><tbody>'
    for x in linhas:
        esc=lambda v: html.escape(str(v if v is not None else ''))
        link=lambda p,t: f'<a href="{esc(Path(p).as_uri())}">{esc(t)}</a>' if p and Path(p).is_file() else ''
        row=[esc(x['pasta']),esc(x['status']),esc(x['sku']),esc(x['titulo']),esc(x['categoria'])+' '+esc(x['category_id']),esc(x['preco_indicativo']),esc(x['motivo']),f'<a href="{esc(x["drive"])}">Abrir pasta no Drive</a>',link(x['anuncio_json'],'Anuncio JSON')+' '+link(x['ficha'],'Ficha'),esc(x['item_id'])]
        cab+='<tr>'+''.join('<td>'+v+'</td>' for v in row)+'</tr>'
    path.write_text(cab+'</tbody></table></html>',encoding='utf-8')
    return path,csv_path,len(linhas)


if __name__ == '__main__':
    try:
        arquivo,csv_arquivo,n=painel()
        print(f'PAINEL GERADO: {arquivo}\nPLANILHA CSV: {csv_arquivo}\nPENDENCIAS: {n}')
        print('Nenhum anuncio foi publicado, alterado ou pausado.')
    except Exception as exc:
        print(f'FALHA AO GERAR PAINEL: {type(exc).__name__}: {exc}',file=sys.stderr)
        sys.exit(1)
