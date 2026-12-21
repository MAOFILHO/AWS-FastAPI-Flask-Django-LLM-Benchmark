// Chat at a fixed arrival rate: a warm-up, then a measured window.
// Also drives the instant scenario, where the runner sets the Mock LLM delay to zero.
import http from 'k6/http';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';

const rate = Number(__ENV.RATE);
const warmup = Number(__ENV.WARMUP_S);
const measure = Number(__ENV.MEASURE_S);
const direct = __ENV.TARGET === 'mock'; // calibration: skip the backend
const app = __ENV.APP_URL || 'http://app:8000';
const url = direct ? 'http://mock-llm:9000/v1/completions' : `${app}/v1/chat`;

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
  if (measuring) started.add(1);
  const res = http.post(url, JSON.stringify(direct ? { prompt: message } : { message }), {
    headers: { 'Content-Type': 'application/json', 'X-Request-Id': `${exec.scenario.name}-${__ENV.REP}-${n}` },
    timeout: '30s',
  });
  if (!measuring || res.status !== 200) return;
  const t = res.timings;
  const ms = t.blocked + t.connecting + t.duration;
  succeeded.add(1);
  total.add(ms);
  added.add(ms - res.json(direct ? 'delay_ms' : 'llm_delay_ms'));
}

export function handleSummary(data) {
  const count = (name) => (data.metrics[name] ? data.metrics[name].values.count : 0);
  const trend = (name) => (data.metrics[name] ? data.metrics[name].values : null);
  const dropped = count('dropped_iterations{scenario:measure}');
  const expected = count('chat_started') + dropped;
  return {
    [__ENV.OUT]: JSON.stringify({
      scenario: __ENV.SCENARIO || 'chat',
      rate,
      rep: Number(__ENV.REP),
      warmup_s: warmup,
      measure_s: measure,
      expected,
      succeeded: count('chat_succeeded'),
      dropped,
      error_rate: expected ? 1 - count('chat_succeeded') / expected : 1,
      added_latency_ms: trend('added_latency_ms'),
      total_latency_ms: trend('total_latency_ms'),
    }, null, 2),
  };
}
