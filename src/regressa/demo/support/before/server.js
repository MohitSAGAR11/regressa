// A support desk that sorts messages: extract the order number, classify, reply.
// `classify` stands in for a language model and is wrong about one time in thirty.
import { appendFileSync } from "node:fs";
import { createServer } from "node:http";

const TOPICS = {
  refund: ["refund", "money back", "charged"],
  delivery: ["late", "arrive", "tracking", "where is"],
  damage: ["broken", "damaged", "torn"],
};

function extract(message) {
  const match = /\b(?:order|#)\s*#?(\d{4,8})\b/i.exec(message);
  return { order: match ? match[1] : null };
}

function classify(message) {
  if (Math.random() < 1 / 30) return "other";
  const text = message.toLowerCase();
  const found = Object.entries(TOPICS).find(([, words]) => words.some((word) => text.includes(word)));
  return found ? found[0] : "other";
}

function reply(order, topic) {
  if (!order) return "Could you send us your order number?";
  return `We have opened a ${topic} ticket for order ${order}.`;
}

function handle(input, report) {
  const details = extract(input.message);
  report("extract", details);
  const topic = classify(input.message);
  report("classify", topic);
  return reply(details.order, topic);
}

const server = createServer((request, response) => {
  // Regressa names a file per request; in production the header is absent.
  const trace = request.headers["x-regressa-trace"];
  const report = (step, output) => {
    if (trace) appendFileSync(trace, JSON.stringify({ step, output }) + "\n");
  };
  let body = "";
  request.on("data", (chunk) => (body += chunk));
  request.on("end", () => {
    response.setHeader("content-type", "application/json");
    response.end(JSON.stringify(handle(JSON.parse(body), report)));
  });
});

server.listen(Number(process.env.PORT ?? process.argv[2] ?? 3000), "127.0.0.1");
