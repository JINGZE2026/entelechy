# RAG Q&A Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Answering questions based on specific documents (基于文档回答, answer from doc)
- Searching knowledge bases (知识库搜索, knowledge search)
- Retrieving relevant context before answering (检索上下文, retrieve context)
- Adding documents to the knowledge base (添加文档, index document, 导入知识)
- Question answering with citations (带引用回答, answer with sources)
- Comparing information across documents (跨文档对比, cross-reference)
- Tasks requiring domain-specific knowledge (领域知识, domain expertise)

**Keywords (Chinese):** 知识库, 检索, RAG, 问答, 文档问答, 上下文, 引用, 索引, 导入
**Keywords (English):** knowledge, retrieve, RAG, Q&A, document QA, context, citation, index, embed

## Level 2 — Execution Steps

### Step 1: Check RAG Availability
1. Check if `rag_pipeline` is available on the agent
2. If not available, inform user that RAG requires RAGPipeline initialization
3. Check `rag_pipeline.chunk_count` - if 0, need to ingest documents first

### Step 2: Document Ingestion (if needed)
1. Accept documents from user (file paths, URLs, or direct text)
2. Use `rag_pipeline.ingest(text, metadata={"source": ...})` to add to pipeline
3. Documents are automatically:
   - Chunked using DocumentChunker (3 strategies: fixed/recursive/semantic)
   - Embedded using Embedder (OpenAI API or hash fallback)
   - Stored in VectorStore (in-memory cosine search + JSON persistence)

### Step 3: Retrieval
1. `results = await rag_pipeline.retrieve(query, top_k=5)`
2. Results are ranked by cosine similarity
3. Each result includes: chunk text, score, source metadata

### Step 4: Augmented Generation
1. Inject retrieved context into the LLM prompt:
   ```
   Based on the following context, answer the question.
   Context: {retrieved_chunks}
   Question: {user_query}
   ```
2. Generate answer using LLM
3. Include citations referencing source documents

### Step 5: Presentation
- Present answer with inline citations
- List source documents with relevance scores
- Note if answer confidence is low (no highly relevant chunks found)
- Suggest adding more documents if knowledge gaps detected

## Level 3 — Examples & Edge Cases

### Example 1: Document Q&A
**User:** "根据这份合同，付款期限是多久？"
**Execution:**
1. ingest(contract_text, metadata={"source": "contract.pdf"})
2. retrieve("付款期限", top_k=3)
3. Generate answer with citation to relevant section

### Example 2: Multi-document Research
**User:** "这几篇论文对AI治理的看法有什么不同？"
**Execution:**
1. Ingest all papers with metadata
2. retrieve("AI治理观点", top_k=5)
3. Compare and contrast across sources

### Example 3: Knowledge Base Query
**User:** "公司政策允许远程办公吗？"
**Execution:**
1. retrieve("远程办公政策", top_k=3)
2. Answer based on company policy documents
3. Cite specific policy sections

### Edge Case 1: No Relevant Documents Found
**Handling:** Inform user, suggest adding relevant documents, provide answer from general knowledge with disclaimer

### Edge Case 2: Conflicting Information Across Documents
**Handling:** Present all perspectives with sources, indicate which is more authoritative, ask user for clarification

### Edge Case 3: Very Large Document
**Handling:** Chunking handles this automatically, but warn user that very long documents may lose some context across chunks

### Edge Case 4: Embedding API Unavailable
**Handling:** Automatic fallback to hash-based pseudo-embeddings, warn that semantic search quality will be reduced

## Tools Used
- `rag_pipeline.ingest(text, metadata)` - Add documents to knowledge base
- `rag_pipeline.retrieve(query, top_k)` - Semantic search
- `rag_pipeline.chunk_count` - Check indexed document count
- DocumentChunker - 3 chunking strategies
- Embedder - OpenAI API or hash fallback
- VectorStore - Cosine similarity search + persistence
