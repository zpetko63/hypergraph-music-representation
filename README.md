# 1970s Rock Music Credits Hypergraph (`rock-credits-hypergraph`)

## Overview
This repository contains a graph and hypergraph learning framework built on `PyTorch Geometric` to model 1970s US/UK rock recording sessions.

Instead of reducing multi-person recording sessions into pairwise cliques, this project models track-level credit lists from MusicBrainz and Discogs as hyperedges over credited musicians, producers, and songwriters. The platform provides a modular data pipeline and experimental scaffold for graph-based machine learning across four primary applications[cite: 1, 2]:

- **Session-Structure Analysis**: Characterizing session size, role mix, and ensemble reuse by genre, label, and year[cite: 2].
- **Collaborator Prediction**: Ranking missing musicians and roles from partial recording credit lists[cite: 2, 5].
- **Scene Discovery**: Grouping artists into scenes using hypergraph clustering and community detection[cite: 2, 5].
- **Bridge-Figure Identification**: Detecting key cross-scene bridging musicians and comparing against historical accounts[cite: 2, 5].

## System Architecture
The repository is structured as a modular engine divided into data ingestion, incidence hypergraph construction, baselines, and hypergraph neural network models[cite: 1, 3, 4]:

```text
├── data/               # Local data storage (MusicBrainz/Discogs dumps, coverage audits, & processed hypergraphs)
├── docs/               # LaTeX source files, project proposal, and thesis documentation
├── notebooks/          # Exploratory data analysis, session statistics, and experimental prototypes
├── src/
│   ├── data/           # Metadata parsers (musicbrainzngs/Discogs), MBID mappers, & PyG hypergraph builders
│   ├── models/         # Architectures (Clique GCN/Node2Vec, Bipartite GraphSAGE, HGNN, HNHN/AllSet)
│   └── utils/          # Evaluation metrics (Recall@k, MRR), logging, and hypergraph modularity helpers
├── checkpoints/        # Saved model weights, training state, and learned embeddings
└── tests/              # Data provenance checks, incidence matrix audits, and pipeline unit tests