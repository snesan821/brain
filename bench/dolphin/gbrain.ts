// gbrain's local PGLite engine. Only the controller can supply history.
import {PGLiteEngine} from './build/gbrain/src/core/pglite-engine.ts'
import {createInterface} from 'node:readline'

const engine = new PGLiteEngine()
await engine.connect({})
await engine.initSchema()
const sql = (s: string, params: unknown[] = []) => engine.executeRaw(s, params)
let frozen = false
for await (const line of createInterface({input: process.stdin})) {
  const {documents, query, limit, freeze} = JSON.parse(line)
  if (documents) {
    if (frozen) throw Error('frozen history')
    await sql('TRUNCATE pages CASCADE')
    await sql(`WITH input AS (
       SELECT 'record-' || n AS slug, body FROM jsonb_array_elements_text($1::jsonb)
         WITH ORDINALITY AS r(body,n)
    ), inserted AS (
       INSERT INTO pages (slug,type,title,compiled_truth)
       SELECT slug,'note','',body FROM input RETURNING id,compiled_truth
    ) INSERT INTO content_chunks (page_id,chunk_index,chunk_text)
         SELECT id,0,compiled_truth FROM inserted`, [JSON.stringify(documents)])
    await sql("UPDATE pages SET text_projection_revision=knowledge_revision")
    await sql('ANALYZE content_chunks')
    await sql('ANALYZE pages')
    if (freeze) {
      await sql('SET default_transaction_read_only = on')
      frozen = true
    }
    console.log(JSON.stringify({count: documents.length}))
  } else {
    const hits = await engine.searchKeyword(query, {limit, orFallback:true})
    console.log(JSON.stringify({ids: hits.map(h=>Number(h.slug.slice(7)))}))
  }
}
await engine.disconnect()
