// Netlify's standalone edition. All session data stays in this browser.
// The key is passed to LangChain at runtime and never placed in graph state.
import {
  Annotation,
  StateGraph,
  START,
  END,
  MemorySaver,
  Command,
  interrupt,
} from '@langchain/langgraph/web'
import { get, set } from './storage'

import prompts from './prompts.json'
import { HumanMessage, SystemMessage } from '@langchain/core/messages'

import { trackCommand } from './commands'
import { AsyncLocalStorageProviderSingleton } from '@langchain/core/singletons'

// Browser runtimes lack Node's AsyncLocalStorage. The confirmation node calls
// interrupt synchronously before any await, so a scoped stack is sufficient.
let activeContext
AsyncLocalStorageProviderSingleton.initializeGlobalInstance({
  getStore: () => activeContext,
  run(context, fn) {
    const previous = activeContext
    activeContext = context
    try {
      return fn()
    } finally {
      activeContext = previous
    }
  },
})

function exclusive(name, fn) {
  return navigator.locks ? navigator.locks.request(name, fn) : fn()
}

async function ask(key, system, content, { vision = false, json = false } = {}) {
  if (!key) throw new Error('Add your Groq API key in Model settings.')
  const { ChatGroq } = await import('@langchain/groq')
  const llm = new ChatGroq({
    apiKey: key,
    model: vision ? 'qwen/qwen3.8-27b' : 'openai/gpt-oss-20b',
    temperature: 0.2,
    maxRetries: 0,
    timeout: 30000,
    ...(!vision ? { reasoningEffort: 'low' } : {}),
  })
  try {
    const result = await llm.invoke(
      [new SystemMessage(system), new HumanMessage({ content })],
      json ? { response_format: { type: 'json_object' } } : {},
    )
    const answer = result.text.trim()
    if (!answer) throw Error('Empty response')
    return answer
  } catch (err) {
    if (err.status === 401) throw Error('Groq rejected the key. Replace it in Model settings.')
    if (err.status === 429) throw Error('Groq rate limit reached. Wait a moment and retry.')
    if (vision)
      throw Error('Groq could not compare these photos. Check Qwen vision model access and try again.')
    throw Error('Groq could not answer. Check your key, connection and model access.')
  }
}
export async function addDocument(file) {
  const pdf = await import('pdfjs-dist')
  pdf.GlobalWorkerOptions.workerSrc = (await import('pdfjs-dist/build/pdf.worker.min.mjs?url')).default
  const doc = await pdf.getDocument({ data: await file.arrayBuffer(), isEvalSupported: false }).promise
  if (doc.numPages > 30) throw Error('Choose a document with up to 30 pages.')
  const { RecursiveCharacterTextSplitter } = await import('@langchain/textsplitters')
  const split = new RecursiveCharacterTextSplitter({ chunkSize: 400, chunkOverlap: 55 })
  const chunks = []
  for (let page = 1; page <= doc.numPages; page++) {
    const content = await (await doc.getPage(page)).getTextContent()
    const text = content.items
      .map((x) => x.str)
      .join(' ')
      .trim()
    for (const part of await split.splitText(text)) chunks.push({ text: part, page, file: file.name })
  }
  if (!chunks.length || chunks.length > 180) throw Error('Use a shorter PDF with selectable text.')
  await set('docs', [...(await uploaded()), ...chunks])
  await set('pdf:' + file.name, file)
}

// The same handbook build supplies the cited passage and the numeric rule.
const windowRule = POLICY_EXCERPTS.find((d) => d.file === 'Returns.pdf' && d.windowDays)
const identify = /^(what|which) (product|item) (is (this|it|that|ord[- ]?\d+)|did i (buy|order))[?.!]?$/i
const checkWindow =
  /^(can (i|we) (still )?return (this|it|that|ord[- ]?\d+)( (item|product|order))?|is (it|this|ord[- ]?\d+) (still )?(returnable|eligible for (a )?return))[?.!]?$/i
const previousQuestions = (history) => history.slice(-4).map(([q]) => q)

function terms(text) {
  const v = new Map()
  for (let t of text.toLowerCase().match(/[\p{L}\p{N}]+/gu) || []) {
    if (
      'what which how much can my do this that is the for your does of about i a an to are when and in it take long'
        .split(' ')
        .includes(t)
    )
      continue
    t = t.replace(/s$/, '')
    if (t === 'fee' || t === 'price' || t === 'charge') t = 'cost'
    v.set(t, (v.get(t) || 0) + 1)
  }
  return v
}
function cosine(a, b) {
  const dot = (x, y) => [...x.entries()].reduce((n, [i, v]) => n + v * (y.get ? y.get(i) || 0 : y[i]), 0)
  return dot(a, b) / (Math.sqrt(dot(a, a) * dot(b, b)) || 1)
}
async function uploaded() {
  const docs = await get('docs')
  return Array.isArray(docs)
    ? docs.filter((d) => typeof d?.text === 'string' && typeof d.file === 'string')
    : []
}
async function retrieve(query) {
  const docs = [...POLICY_EXCERPTS, ...(await uploaded())]
  const vectors = docs.map((d) => terms(d.file.replace(/\.pdf$/i, '') + ' ' + d.text))
  const q = terms(query)
  // Downweight terms common to many chunks.
  const frequency = new Map()
  for (const v of vectors) for (const t of v.keys()) frequency.set(t, (frequency.get(t) || 0) + 1)
  for (const v of [...vectors, q])
    for (const [t, count] of v)
      v.set(t, (1 + Math.log(count)) * Math.log(1 + docs.length / (frequency.get(t) || 1)))
  return docs
    .map((d, i) => ({
      ...d,
      score:
        cosine(q, vectors[i]) *
        (q.has(
          d.file
            .toLowerCase()
            .replace(/\.pdf$/, '')
            .replace(/s$/, ''),
        )
          ? 1.45
          : 1),
    }))
    .filter((d) => d.score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, 3)
}
function dataUrl(blob) {
  return new Promise((ok, fail) => {
    const r = new FileReader()
    r.onload = () => ok(r.result)
    r.onerror = fail
    r.readAsDataURL(blob)
  })
}

const State = Annotation.Root(
  Object.fromEntries(
    'question history oid action query order answer sources evidence trace pending'
      .split(' ')
      .map((k) => [k, Annotation()]),
  ),
)
export function run(request, key, orders) {
  return exclusive('resolve-chat:' + request.thread, () => invoke(request, key, orders))
}

async function invoke({ question, thread, photo, decision, interruptId, orderId }, key, orders) {
  if (!decision && !key && (photo || !trackCommand.test(question)))
    throw Error('Add a Groq API key to continue.')
  async function route(s) {
    const id = question.match(/\bORD[- ]?(\d+)\b/i)
    const oid = id ? 'ORD' + id[1] : s.oid
    const history = s.history || []
    const trace = [history.length ? 'Conversation restored' : 'New conversation']
    let action = 'policy',
      query = question
    // An explicit command may start a confirmation. Only a human can finish it.
    const register =
      /^(?:please )?(?:(?:return|refund) (?:ord[- ]?\d+|it|this(?: (?:item|order|product))?)|(?:start|initiate|request) (?:a |the |my )?return(?: (?:for )?(?:ord[- ]?\d+|it|this))?)[.!]?$/i.test(
        question,
      )
    if (photo) action = register ? 'refund' : 'photo'
    else if (trackCommand.test(question)) action = 'track'
    else {
      const raw = await ask(
        key,
        prompts.router,
        JSON.stringify({ history: previousQuestions(history), question }),
        { json: true },
      )
      const plan = JSON.parse(raw)
      if (register) action = 'refund'
      else if (identify.test(question)) action = 'track'
      else if (checkWindow.test(question) || plan.action === 'eligibility') action = 'eligibility'
      else if (
        plan.action === 'track' &&
        !/policy|refund|warranty|return|cost|fee|how long/i.test(question)
      )
        action = 'track'
      query = question + ' ' + (plan.query || '')
      trace.push('Groq routing · ' + action)
    }
    return {
      question,
      history,
      oid,
      action,
      query,
      trace,
      order: [],
      pending: false,
      sources: [],
      answer: '',
      evidence: '',
    }
  }
  async function comparePhoto(order, request = 'Compare this return photo.') {
    if (!photo) throw Error('Attach a clear photo of this product first.')
    if (!key) throw Error('Add a Groq key to check this photo.')
    const response = await fetch('/products/' + order[2] + '.jpg')
    if (!response.ok) throw Error('The catalog photo could not load.')
    const ref = await dataUrl(await response.blob())
    return ask(
      key,
      prompts.vision,
      [
        { type: 'text', text: 'Catalog item: ' + order[1] + '. ' + request },
        ...[ref, 'data:image/jpeg;base64,' + photo].map((url) => ({
          type: 'image_url',
          image_url: { url },
        })),
      ],
      { vision: true },
    )
  }
  const likelyMatch = (report) => /^likely match(?:[.:,!\s–—-]|$)/i.test(report?.trim() || '')
  async function lookup(s) {
    const order = orders.find((x) => x[0] === s.oid)
    const trace = [...s.trace, 'Order lookup']
    if (!order)
      return { answer: 'Choose an order or include its ID, for example ORD102.', trace, oid: '' }
    const [id, name, image, , days] = order
    const status = days < 0 ? 'due in ' + -days : 'delivered ' + days
    let answer =
      id +
      ' · ' +
      name +
      ' — ' +
      status +
      ' day' +
      (Math.abs(days) === 1 ? '' : 's') +
      (days < 0 ? '' : ' ago') +
      '.'
    let evidence = ''
    if (photo && s.action === 'photo') {
      evidence = await comparePhoto(order, question)
      trace.push('Groq Vision compared two photos')
    }
    return { trace, order, answer, evidence }
  }
  async function search(s) {
    const sources = await retrieve(s.query)
    return { sources, trace: [...s.trace, 'Retrieved ' + sources.length + ' PDF passages'] }
  }
  async function respond(s) {
    const passages = s.sources.map((d, i) => [i + 1, d.file, d.page, d.text])
    const answer = await ask(
      key,
      prompts.answer,
      JSON.stringify({ history: previousQuestions(s.history), question, passages }),
    )
    return { answer, trace: [...s.trace, 'Groq generated the answer'] }
  }
  // Registration and explanation use one decision. No generated prose can reverse it.
  async function returnWindow(s) {
    const [id, , , , days] = s.order
    const limit = windowRule.windowDays
    const slot = 'groq-return:' + id
    const left = limit - days
    const status =
      days === 0 ? 'Delivered today.' : 'Delivered ' + days + (days === 1 ? ' day ago.' : ' days ago.')
    let answer,
      pending = false
    if (days < 0) answer = id + ' is still in transit. You can request a return after delivery.'
    else if (left < 0) answer = status + ' The ' + limit + '-day return window has closed.'
    else {
      let result = id + ' is within the ' + limit + '-day return window.'
      if (await get(slot)) result = 'A mock return already exists for ' + id + '.'
      else if (s.action === 'refund') {
        pending = true
        result = id + ' is eligible for a return.'
      }
      const remaining =
        left === 0
          ? 'Today is the last eligible day.'
          : left + (left === 1 ? ' day left' : ' days left') + ' in the ' + limit + '-day window.'
      answer = result + ' ' + status + ' ' + remaining
    }
    return {
      pending,
      answer: answer + ' [1]',
      sources: [windowRule],
      trace: [...s.trace, 'Checked Returns.pdf against the delivery record', answer],
    }
  }
  function confirmReturn(s) {
    const [id, product, , amount] = s.order
    const proof = interrupt({ stage: 'photo', orderId: id, product, amount })
    if (proof === 'cancel')
      return {
        pending: false,
        answer: 'Cancelled. No new return was registered for ' + id + '.',
        sources: [],
        trace: [...s.trace, 'LangGraph resumed · cancelled before photo'],
      }
    if (!likelyMatch(proof?.report)) throw Error('A matching product photo is required.')
    return {
      evidence: proof.report,
      trace: [...s.trace, 'Groq Vision compared the return photo with the catalog'],
    }
  }
  async function finalizeReturn(s) {
    const [id, product, , amount] = s.order
    if (!likelyMatch(s.evidence)) throw Error('A matching product photo is required.')
    const choice = interrupt({ stage: 'confirm', orderId: id, product, amount })
    let answer
    if (choice === 'cancel') answer = 'Cancelled. No new return was registered for ' + id + '.'
    else if (choice === 'confirm') {
      const slot = 'groq-return:' + id
      answer = await exclusive(slot, async () => {
        if (await get(slot)) return 'A mock return already exists for ' + id + '.'
        const item = orders.find((o) => o[0] === id)
        if (
          !item ||
          item[1] !== product ||
          item[3] !== amount ||
          item[4] < 0 ||
          item[4] > windowRule.windowDays
        )
          return 'The order changed. Check ' + id + ' again before starting a return.'
        await set(slot, true)
        return 'OK, we’ll process your return for ' + id + ' (' + product + '). This is a demo request.'
      })
    } else throw Error('Unknown return decision.')
    return {
      pending: false,
      answer,
      sources: [],
      trace: [...s.trace, 'LangGraph resumed · ' + choice, answer],
    }
  }

  const saver = new MemorySaver()
  const slot = 'groq-graph:' + thread
  const saved = await get(slot)
  if (saved) Object.assign(saver, saved)
  const graph = new StateGraph(State)
    .addNode('route', route)
    .addNode('lookup', lookup)
    .addNode('search', search)
    .addNode('respond', respond)
    .addNode('returnWindow', returnWindow)
    .addNode('confirmReturn', confirmReturn)
    .addNode('finalizeReturn', finalizeReturn)
    .addNode('remember', (s) => ({
      history: [...s.history, [s.question, s.answer + ' ' + s.evidence]].slice(-8),
    }))
    .addEdge(START, 'route')
    .addConditionalEdges('route', (s) => (s.action === 'policy' ? 'search' : 'lookup'))
    .addConditionalEdges('lookup', (s) =>
      ['refund', 'eligibility'].includes(s.action) && s.order.length ? 'returnWindow' : 'remember',
    )
    .addEdge('search', 'respond')
    .addEdge('respond', 'remember')
    .addConditionalEdges('returnWindow', (s) => (s.pending ? 'confirmReturn' : 'remember'))
    .addConditionalEdges('confirmReturn', (s) => (s.pending ? 'finalizeReturn' : 'remember'))
    .addEdge('finalizeReturn', 'remember')
    .addEdge('remember', END)
    .compile({ checkpointer: saver })
  const config = { configurable: { thread_id: thread } }
  const current = saved ? await graph.getState(config) : null
  const paused = current?.tasks.flatMap((t) => t.interrupts)[0]
  if (
    decision &&
    (!['photo', 'confirm', 'cancel'].includes(decision) ||
      !paused ||
      paused.id !== interruptId ||
      paused.value.orderId !== orderId)
  ) {
    throw Error('This confirmation is no longer active. Open a new chat to check the order.')
  }
  let state
  if (paused && !decision) state = { ...current.values, __interrupt__: [paused] }
  else {
    let choice = decision
    const stage = paused?.value.stage || 'photo'
    if (decision === 'photo') {
      if (stage !== 'photo') throw Error('Photo already checked.')
      const report = await comparePhoto(current.values.order)
      if (!likelyMatch(report))
        throw Error('The photo could not be matched to this item. Try a clear view of the full product.')
      choice = { report }
    }
    if (decision === 'confirm' && stage !== 'confirm')
      throw Error('A matching product photo is required before Yes.')
    state = await graph.invoke(decision ? new Command({ resume: choice }) : { question }, config)
    await set(slot, { storage: saver.storage, writes: saver.writes })
  }
  const { answer, trace, evidence, sources, order } = state
  const result = { answer, trace, evidence, sources, order }
  const pause = state.__interrupt__?.[0]
  if (pause) {
    result.pending = { ...pause.value, interruptId: pause.id }
    result.trace = [
      ...trace,
      pause.value.stage === 'confirm'
        ? 'LangGraph paused · waiting for your decision'
        : 'LangGraph paused · photo required',
    ]
  }
  return result
}
