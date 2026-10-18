# Índice de laboratórios

Esta página organiza a documentação acadêmica por laboratório. Cada
laboratório mantém seus textos, atividades, diagramas, ADRs, evidências e
capturas em uma hierarquia própria da Wiki.

[[_TOC_]]

## Laboratórios disponíveis

- [Laboratório 3 — Modernização incremental do OCR](/docs/laboratorio-3)

## Padrão para próximos laboratórios

Cada novo laboratório deve possuir uma página-sumário `docs/laboratorio-N.md`
e seus artefatos em `docs/laboratorio-N/`. Essa organização faz o nome do
laboratório funcionar como página navegável e como pai das páginas internas na
Wiki do GitLab.

```text
docs.md
docs/
├── laboratorio-3.md
├── laboratorio-3/
└── laboratorio-N.md
    └── laboratorio-N/
```

Um laboratório novo não deve alterar evidências ou resultados observados em um
laboratório anterior.
