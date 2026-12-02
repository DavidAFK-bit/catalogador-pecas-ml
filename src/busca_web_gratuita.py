"""Independent web discovery. Snippets are leads, never verified sale prices."""
import copy
import re
from urllib.parse import urlsplit

def _texto(value):
    return ' '.join(str(value or '').split())[:100]

def consultas(identificacao):
    codigos=[]
    for v in [identificacao.get('codigo_oem'), *(identificacao.get('codigo_oem_candidatos') or [])]:
        if isinstance(v,dict): v=v.get('codigo') or v.get('valor')
        t=_texto(v)
        if len(t)>=4 and t not in codigos: codigos.append(t)
    nome=_texto(identificacao.get('nome_tecnico'))
    marca=_texto(identificacao.get('fabricante') or identificacao.get('marca'))
    result=[]
    for code in codigos[:3]:
        code=code.replace('"','')
        result.append(f'{marca} {code}'.strip())
    if nome or marca: result.append(f'{nome} {marca}'.strip())
    return result[:4]

def codigo_exato(codigo, texto):
    chars=re.sub(r'[^A-Za-z0-9]', '', str(codigo))
    if len(chars)<4: return False
    pattern=r'(?<![A-Za-z0-9])'+r'[\s.\-]*'.join(map(re.escape, chars))+r'(?![A-Za-z0-9])'
    return re.search(pattern, str(texto), re.IGNORECASE) is not None

def url_publica(url):
    import ipaddress
    try:
        p=urlsplit(url)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:
            return False
        host=p.hostname.lower()
        if host=='localhost' or host.endswith(('.local','.localhost')): return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return '.' in host
    except ValueError:
        return False

def buscar(identificacao, logger=None):
    try:
        from ddgs import DDGS
    except ImportError:
        from gemini_gratuito import GeminiBloqueado
        raise GeminiBloqueado('GEMINI_BLOQUEADO: biblioteca ddgs ausente. Execute python -m pip install ddgs antes de retomar.') from None
    fontes=[]; descartadas=[]; vistos=set(); queries=consultas(identificacao)
    if not queries: return {'consultas':[],'fontes':[],'avisos':['Nenhum codigo ou nome suficiente para pesquisar.']}
    avisos=[]
    engine=DDGS(timeout=30)
    for query in queries:
        if logger: logger.escrever('Busca web independente: '+query)
        try:
            hits=engine.text(query,region='br-pt',max_results=5,backend='auto')
        except Exception:
            avisos.append('Busca indisponivel para uma consulta; revisar fontes manualmente.')
            continue
        for hit in hits or []:
            if not isinstance(hit,dict): continue
            url=str(hit.get('href') or hit.get('url') or '').strip()
            if not url_publica(url) or url in vistos: continue
            vistos.add(url)
            codes=[identificacao.get('codigo_oem'), *(identificacao.get('codigo_oem_candidatos') or [])]
            codes=[c.get('codigo') or c.get('valor') if isinstance(c,dict) else c for c in codes]
            codes=[str(c) for c in codes if c]
            haystack=' '.join(str(hit.get(k) or '') for k in ('title','body'))
            if codes and not any(codigo_exato(c, haystack) for c in codes):
                descartadas.append({'url':url,'titulo':str(hit.get('title') or '')[:300], 'motivo':'Codigo completo nao consta no titulo/trecho; nao usar como evidencia.'})
                continue
            fontes.append({'url':url,'titulo':str(hit.get('title') or '')[:300],
                           'trecho':str(hit.get('body') or '')[:1800],
                           'consulta':query,'origem':'busca_web_trecho','pagina_lida':False})
    if not fontes: avisos.append('Nenhuma fonte retornada. Nao confirmar compatibilidade nem preco.')
    return {'consultas':queries,'fontes':fontes[:20],'descartadas':descartadas,'avisos':avisos}

def limitar_resultado(resultado, evidencia, identificacao):
    """Never let a model manufacture evidence, compatibility confirmation or prices."""
    if not isinstance(resultado,dict): raise ValueError('A pesquisa deve retornar um objeto JSON.')
    urls={x['url'] for x in evidencia.get('fontes',[])}
    resultado['fontes']=[{'url':x['url'],'tipo':'OUTRO','confiabilidade':'BAIXA',
                          'descricao':'Resultado de busca; pagina nao conferida. '+x.get('titulo','')}
                         for x in evidencia.get('fontes',[])]
    resultado['consultas_realizadas']=evidencia.get('consultas',[])
    provaveis=resultado.get('compatibilidades_provaveis') or []
    confirmadas=resultado.get('compatibilidades_confirmadas') or []
    if not isinstance(provaveis,list): provaveis=[]
    if not isinstance(confirmadas,list): confirmadas=[]
    resultado['compatibilidades_provaveis']=provaveis+confirmadas
    resultado['compatibilidades_confirmadas']=[]
    # Only preserve a code actually read from the piece. A snippet is insufficient
    # to replace a code or promote it to CONFIRMADO.
    codigo=identificacao.get('codigo_oem')
    resultado['codigo_oem_confirmado']=codigo or ''
    resultado['codigo_oem_status']='PROVAVEL' if codigo and evidencia.get('fontes') else 'INCONCLUSIVO'
    resultado['dados_nao_confirmados']=list(resultado.get('dados_nao_confirmados') or []) if isinstance(resultado.get('dados_nao_confirmados'),list) else []
    resultado['dados_nao_confirmados'].append('Pesquisa por trechos: conferir paginas, codigo, compatibilidades e precos antes de vender.')
    resultado['dados_nao_confirmados'].extend(evidencia.get('avisos',[]))
    ml=resultado.get('mercado_livre')
    if not isinstance(ml,dict): ml={}
    leads=[]
    for item in ml.get('anuncios_encontrados',[]) or []:
        if not isinstance(item,dict) or item.get('url') not in urls: continue
        item=copy.deepcopy(item)
        item.update(preco=0,comparavel=False,preco_verificado_api=False,fonte='busca_web_trecho')
        leads.append(item)
    # Snippet matches do not justify replacing the photographed object.
    nome_visual=identificacao.get('nome_tecnico')
    if nome_visual:
        nome_pesquisa=resultado.get('nome_mercado')
        resultado['nome_mercado']=nome_visual
        ml['titulo_sugerido']=' '.join(str(x) for x in (nome_visual, codigo) if x)[:60]
        if nome_pesquisa and str(nome_pesquisa).casefold()!=str(nome_visual).casefold():
            ml['categoria_sugerida']=''
            resultado['dados_nao_confirmados'].append('Nome sugerido pela busca: '+str(nome_pesquisa)+'. Nao substitui a identificacao visual; revisar tipo de peca e categoria.')
    ml['anuncios_encontrados']=leads
    resultado['mercado_livre']=ml
    return resultado
