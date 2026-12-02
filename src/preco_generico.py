"""Preco administrativo para criar e pausar; nunca autoriza ativacao definitiva."""
import math
PRECO_GENERICO = 9999.90

def preco_positivo(valor):
    return (isinstance(valor,(int,float)) and not isinstance(valor,bool)
            and math.isfinite(valor) and valor > 0)

def preparar_documento(documento):
    dados=documento.setdefault('anuncio',{})
    if not preco_positivo(dados.get('preco')):
        dados['preco']=PRECO_GENERICO
        documento.setdefault('precificacao',{}).update({
            'preco_sugerido':PRECO_GENERICO,'preco_generico':True,
            'origem_preco':'GENERICO_PARA_PAUSA','preco_aproximado':True,
            'autorizado_ativar_automaticamente':False,
            'revisao_preco_obrigatoria':True})
    if documento.get('precificacao',{}).get('preco_generico'):
        documento['pronto_para_publicacao']=False
        documento['decisao_publicacao']='PUBLICAR_PAUSADO'
        documento['status_inicial_mercado_livre']='paused'
    return documento

def configurar_payload_pausado(payload, validar):
    """Prefere pausa na criacao; restaura fluxo antigo se status e recusado."""
    payload['status']='paused'
    quantidade=payload.get('available_quantity')
    if (not isinstance(quantidade,int) or isinstance(quantidade,bool)
            or quantidade <= 0):
        payload['available_quantity']=1
    aceito=validar(payload)
    if aceito is False:
        payload.pop('status',None)
        return 'FALLBACK_CRIAR_E_PAUSAR_IMEDIATAMENTE'
    # Inconclusivo nao bloqueia: resposta real da criacao decide.
    return 'TENTATIVA_CRIACAO_DIRETA_PAUSADA'
