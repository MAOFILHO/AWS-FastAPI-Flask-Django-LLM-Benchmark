// Streaming chat at a fixed arrival rate. Added Latency here is time to first token minus the
// Mock LLM's deliberate first-token delay.
import sse from 'k6/x/sse';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

const rate = Number(__ENV.RATE);
const warmup = Number(__ENV.WARMUP_S);
const measure = Number(__ENV.MEASURE_S);
const direct = __ENV.TARGET === 'mock'; // calibration: skip the backend
const expectedTokens = Number(__ENV.STREAM_TOKENS || 50);

const arrivals = (duration, startTime) => ({
  executor: 'constant-arrival-rate',
  rate,
  timeUnit: '1s',
  duration: `${duration}s`,
  startTime: `${startTime}s`,
  gracefulStop: '31s',
  preAllocatedVUs: Math.min(rate * 3, 3000),
  maxVUs: Math.min(rate * 32, 5000),
});

export const options = {
  scenarios: { warmup: arrivals(warmup, 0), measure: arrivals(measure, warmup) },
  // Always passes; naming the sub-metric here is what makes k6 report it.
  thresholds: { 'dropped_iterations{scenario:measure}': ['count>=0'] },
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
};

const started = new Counter('chat_started');
const succeeded = new Counter('chat_succeeded');
const added = new Trend('added_latency_ms');
const total = new Trend('total_latency_ms');
const firstToken = new Trend('first_token_ms');

const messages = [
  'How long do refunds take to reach my payment method?',
  'When will express shipping arrive?',
  'I need to reset my account password',
  'Can I cancel my subscription and keep access?',
];

export default function () {
  const n = exec.scenario.iterationInTest;
  const measuring = exec.scenario.name === 'measure';
  const message = messages[n % messages.length];
  const headers = { 'X-Request-Id': `${exec.scenario.name}-${__ENV.REP}-${n}` };
  const params = direct
    ? { method: 'POST', body: JSON.stringify({ prompt: message, stream: true }),
        headers: { ...headers, 'Content-Type': 'application/json' }, timeout: '30s' }
    : { method: 'GET', headers, timeout: '30s' };
  const url = direct
    ? 'http://mock-llm:9000/v1/completions'
    : `${__ENV.APP_URL || 'http://app:8000'}/v1/chat/stream?message=${encodeURIComponent(message)}`;
  if (measuring) started.add(1);

  const start = Date.now();
  let firstAt = null;
  let tokens = 0;
  let delay = null;
  let failed = false;
  const res = sse.open(url, params, (client) => {
    client.on('event', (event) => {
      const data = JSON.parse(event.data);
      if (direct ? data.done : event.name === 'done') {
        delay = direct ? data.delay_ms : data.llm_delay_ms;
        client.close();
      } else {
        if (firstAt === null) firstAt = Date.now();
        tokens++;
      }
    });
    client.on('error', () => { failed = true; });
  });
  const end = Date.now();
  // Success means a 200, every token, and the final event, with no read errors.
  if (!measuring || failed || !res || res.status !== 200 || delay === null || tokens !== expectedTokens) return;
  succeeded.add(1);
  firstToken.add(firstAt - start);
  added.add(firstAt - start - delay);
  total.add(end - start);
}

export function handleSummary(data) {
  const count = (name) => (data.metrics[name] ? data.metrics[name].values.count : 0);
  const trend = (name) => (data.metrics[name] ? data.metrics[name].values : null);
  const dropped = count('dropped_iterations{scenario:measure}');
  const expected = count('chat_started') + dropped;
  return {
    [__ENV.OUT]: JSON.stringify({
      scenario: 'stream',
      rate,
      rep: Number(__ENV.REP),
      warmup_s: warmup,
      measure_s: measure,
      expected,
      succeeded: count('chat_succeeded'),
      dropped,
      error_rate: expected ? 1 - count('chat_succeeded') / expected : 1,
      added_latency_ms: trend('added_latency_ms'),
      first_token_ms: trend('first_token_ms'),
      total_latency_ms: trend('total_latency_ms'),
    }, null, 2),
  };
}
