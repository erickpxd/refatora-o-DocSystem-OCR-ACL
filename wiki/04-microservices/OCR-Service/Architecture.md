---
title: "Arquitetura do OCR Service"
---

A camada HTTP valida autenticação, versão, multipart e limites. O motor prepara as páginas, extrai texto e monta o resultado de acordo com as opções. Módulos de Tesseract, pré-processamento e layout separam o processamento de imagem do contrato público.

A ACL do Paperless traduz o resultado, verifica identificador e checksums e o adapta ao parser. O processamento usa a imagem do serviço com as dependências nativas de OCR.

[Código do serviço](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/src/ocr_service/main.py) · [Componentes no Paperless](/03-architecture/C4-Component)
