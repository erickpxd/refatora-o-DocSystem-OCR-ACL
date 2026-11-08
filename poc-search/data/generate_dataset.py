"""Gera um dataset sintético (80 documentos) no formato de documentos do Paperless-ngx.

Os campos espelham o modelo `documents.Document` do monólito (title, content, correspondent,
document_type, tags, created, owner, permissões de visualização) para que a PoC trabalhe com
dados realistas sem depender de documentos pessoais reais.

Uso: python data/generate_dataset.py  -> grava data/documents.json
"""
import json
import random
from datetime import date, timedelta
from pathlib import Path

random.seed(42)

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]

TEMPLATES = [
    {
        "document_type": "Fatura", "tags": ["financeiro", "energia", "casa"],
        "correspondents": ["Enel Distribuição", "CEMIG", "Light"],
        "title": "Conta de energia elétrica - {mes}/{ano}",
        "content": ("Fatura de energia elétrica referente a {mes} de {ano}. Consumo de {kwh} kWh "
                    "no período. Valor total a pagar R$ {valor}. Vencimento em {venc}. "
                    "Bandeira tarifária {bandeira}. Unidade consumidora 00{uc}. "
                    "Pague via boleto ou débito automático."),
    },
    {
        "document_type": "Fatura", "tags": ["financeiro", "água", "casa"],
        "correspondents": ["Sabesp", "Copasa"],
        "title": "Conta de água e esgoto - {mes}/{ano}",
        "content": ("Conta de água e esgoto do mês de {mes} de {ano}. Consumo medido de {m3} metros "
                    "cúbicos. Valor R$ {valor}, vencimento {venc}. Hidrômetro número {uc}. "
                    "Tarifa residencial de saneamento básico."),
    },
    {
        "document_type": "Fatura", "tags": ["financeiro", "internet", "casa"],
        "correspondents": ["Vivo Fibra", "Claro Net"],
        "title": "Fatura de internet banda larga - {mes}/{ano}",
        "content": ("Fatura do plano de internet fibra óptica {mbps} Mbps referente a {mes}/{ano}. "
                    "Valor mensal R$ {valor}. Inclui telefone fixo ilimitado e roteador Wi-Fi em comodato. "
                    "Vencimento {venc}."),
    },
    {
        "document_type": "Nota Fiscal", "tags": ["financeiro", "compras", "garantia"],
        "correspondents": ["Magazine Luiza", "KaBuM!", "Amazon Brasil"],
        "title": "Nota fiscal - compra de {produto}",
        "content": ("Nota fiscal eletrônica NF-e número {nf}. Produto: {produto}. Quantidade 1. "
                    "Valor total R$ {valor}. Forma de pagamento cartão de crédito em {parcelas}x. "
                    "Garantia do fabricante de 12 meses. Data de emissão {venc}."),
    },
    {
        "document_type": "Contrato", "tags": ["jurídico", "casa", "aluguel"],
        "correspondents": ["Imobiliária Lar Doce Lar", "QuintoAndar"],
        "title": "Contrato de locação residencial - {rua}",
        "content": ("Contrato de locação de imóvel residencial situado na {rua}. Prazo de 30 meses. "
                    "Valor do aluguel mensal R$ {valor}, reajustado anualmente pelo IGP-M. "
                    "Locatário responsável por IPTU e condomínio. Multa rescisória de três aluguéis. "
                    "Garantia: seguro fiança."),
    },
    {
        "document_type": "Contrato", "tags": ["jurídico", "trabalho"],
        "correspondents": ["TechSoft Ltda", "Banco Horizonte S.A."],
        "title": "Contrato de trabalho - {cargo}",
        "content": ("Contrato individual de trabalho por prazo indeterminado para o cargo de {cargo}. "
                    "Salário mensal R$ {valor}. Jornada de 40 horas semanais em regime híbrido. "
                    "Benefícios: vale-refeição, plano de saúde e previdência privada. Regido pela CLT."),
    },
    {
        "document_type": "Holerite", "tags": ["financeiro", "trabalho", "salário"],
        "correspondents": ["TechSoft Ltda", "Banco Horizonte S.A."],
        "title": "Holerite - {mes}/{ano}",
        "content": ("Demonstrativo de pagamento de salário referente a {mes}/{ano}. Salário bruto R$ {valor}. "
                    "Descontos de INSS, IRRF e vale-transporte. Depósito de FGTS no mês. "
                    "Líquido creditado em conta corrente."),
    },
    {
        "document_type": "Declaração", "tags": ["impostos", "financeiro", "receita federal"],
        "correspondents": ["Receita Federal"],
        "title": "Declaração de Imposto de Renda {ano}",
        "content": ("Declaração de ajuste anual do imposto de renda pessoa física IRPF exercício {ano}. "
                    "Rendimentos tributáveis R$ {valor}. Restituição prevista de R$ {valor2}. "
                    "Recibo de entrega número {nf}. Deduções com saúde e educação."),
    },
    {
        "document_type": "Laudo Médico", "tags": ["saúde"],
        "correspondents": ["Laboratório Fleury", "Hospital Santa Clara", "Clínica Vida"],
        "title": "Resultado de exame - {exame}",
        "content": ("Resultado de exame laboratorial: {exame}. Material coletado em {venc}. "
                    "Valores de referência dentro da normalidade. Médico solicitante Dr. Carlos Mendes, CRM 12345. "
                    "Recomenda-se retorno em consulta."),
    },
    {
        "document_type": "Receita", "tags": ["saúde", "farmácia"],
        "correspondents": ["Clínica Vida", "Hospital Santa Clara"],
        "title": "Receita médica - {remedio}",
        "content": ("Receituário médico. Prescrição de {remedio}, tomar um comprimido a cada 8 horas por 7 dias. "
                    "Uso oral. Paciente orientado sobre efeitos colaterais. Validade da receita 30 dias."),
    },
    {
        "document_type": "Apólice", "tags": ["seguro", "veículo"],
        "correspondents": ["Porto Seguro", "Allianz Seguros"],
        "title": "Apólice de seguro auto {ano}",
        "content": ("Apólice de seguro automotivo vigência de 12 meses a partir de {venc}. Veículo {carro}. "
                    "Cobertura compreensiva contra colisão, roubo e furto, danos a terceiros. "
                    "Franquia R$ {valor2}. Prêmio total R$ {valor}. Assistência 24 horas e guincho."),
    },
    {
        "document_type": "Boleto", "tags": ["financeiro", "veículo", "impostos"],
        "correspondents": ["Secretaria da Fazenda"],
        "title": "IPVA {ano} - {carro}",
        "content": ("Guia de recolhimento do imposto sobre a propriedade de veículos automotores IPVA {ano}. "
                    "Veículo {carro}. Valor integral R$ {valor} ou parcelado em 3 vezes. Licenciamento anual incluso."),
    },
    {
        "document_type": "Boleto", "tags": ["financeiro", "casa", "condomínio"],
        "correspondents": ["Condomínio Residencial Primavera"],
        "title": "Boleto de condomínio - {mes}/{ano}",
        "content": ("Boleto da taxa condominial de {mes}/{ano}. Valor R$ {valor}, inclui fundo de reserva e "
                    "rateio de manutenção do elevador. Vencimento {venc}. Assembleia geral marcada para o próximo mês."),
    },
    {
        "document_type": "Certificado", "tags": ["educação", "carreira"],
        "correspondents": ["Alura", "Coursera", "Universidade Federal"],
        "title": "Certificado de conclusão - {curso}",
        "content": ("Certificamos que o aluno concluiu o curso {curso} com carga horária de {horas} horas. "
                    "Aproveitamento final de 9,5. Certificado emitido digitalmente com código de verificação {nf}."),
    },
    {
        "document_type": "Manual", "tags": ["garantia", "casa"],
        "correspondents": ["Samsung", "Brastemp", "LG Electronics"],
        "title": "Manual do usuário - {eletro}",
        "content": ("Manual de instruções do {eletro}. Leia atentamente antes de usar. Instalação, limpeza e "
                    "manutenção preventiva. Solução de problemas comuns. Termo de garantia e rede de assistência técnica autorizada."),
    },
    {
        "document_type": "Comprovante", "tags": ["viagem", "financeiro"],
        "correspondents": ["LATAM Airlines", "Azul Linhas Aéreas", "Booking.com"],
        "title": "Comprovante de viagem - {cidade}",
        "content": ("Confirmação de reserva para {cidade}. Passagem aérea ida e volta e hospedagem em hotel "
                    "por 5 noites com café da manhã. Localizador {nf}. Valor total R$ {valor}. "
                    "Check-in online disponível 48 horas antes do embarque."),
    },
]

FILL = {
    "produto": ["notebook Dell Inspiron", "smartphone Samsung Galaxy", "monitor LG 27 polegadas",
                "geladeira Brastemp Frost Free", "cadeira de escritório ergonômica", "fone Bluetooth JBL"],
    "rua": ["Rua das Acácias, 120", "Avenida Paulista, 900", "Rua Bahia, 45", "Rua Sete de Setembro, 300"],
    "cargo": ["Desenvolvedor de Software Pleno", "Analista de Dados", "Engenheiro DevOps"],
    "exame": ["hemograma completo", "glicemia em jejum", "colesterol total e frações", "TSH e T4 livre"],
    "remedio": ["amoxicilina 500mg", "ibuprofeno 400mg", "losartana 50mg"],
    "carro": ["Honda Civic 2020", "Fiat Argo 2022", "Toyota Corolla 2019"],
    "curso": ["Arquitetura de Microsserviços", "Docker e Kubernetes", "Python para Ciência de Dados",
              "Elasticsearch na prática"],
    "eletro": ["ar-condicionado split inverter", "máquina de lavar 12kg", "smart TV 55 polegadas"],
    "cidade": ["Salvador", "Florianópolis", "Lisboa", "Buenos Aires"],
    "bandeira": ["verde", "amarela", "vermelha patamar 1"],
}

USERS = [1, 2, 3]  # ids de usuários do Paperless (owner / viewers)


def build(n=80):
    docs = []
    base = date(2023, 1, 1)
    for i in range(1, n + 1):
        t = TEMPLATES[(i - 1) % len(TEMPLATES)]
        created = base + timedelta(days=random.randint(0, 700))
        mes, ano = MESES[created.month - 1], created.year
        values = {k: random.choice(v) for k, v in FILL.items()}
        values.update(
            mes=mes, ano=ano, venc=(created + timedelta(days=10)).strftime("%d/%m/%Y"),
            valor=f"{random.uniform(80, 9000):.2f}".replace(".", ","),
            valor2=f"{random.uniform(50, 3000):.2f}".replace(".", ","),
            kwh=random.randint(120, 650), m3=random.randint(8, 30), mbps=random.choice([300, 500, 700]),
            uc=random.randint(100000, 999999), nf=random.randint(10000000, 99999999),
            parcelas=random.choice([1, 3, 6, 10]), horas=random.choice([20, 40, 60, 120]),
        )
        owner = random.choice(USERS)
        viewers = sorted({u for u in USERS if u != owner and random.random() < 0.3})
        docs.append({
            "id": i,
            "title": t["title"].format(**values),
            "content": t["content"].format(**values),
            "correspondent": random.choice(t["correspondents"]),
            "document_type": t["document_type"],
            "tags": t["tags"],
            "created": created.isoformat(),
            "owner_id": owner,
            "viewer_ids": viewers,
            "version": 1,  # versão/updated_at do monólito -> usada para ordenação de eventos
        })
    return docs


if __name__ == "__main__":
    out = Path(__file__).with_name("documents.json")
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{out} gerado")

