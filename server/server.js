import Fastify from 'fastify';
import cors from '@fastify/cors';

const host = process.env.HOST || '127.0.0.1';
const port = Number(process.env.PORT || 3000);

const app = Fastify({ logger: true });

await app.register(cors, { origin: true });

app.get('/', async () => {
  return { name: 'OpenDevBase', service: 'backend', status: 'running' };
});

app.get('/api/health', async () => {
  return { status: 'ok', time: new Date().toISOString() };
});

app.get('/api/time', async () => {
  return { time: new Date().toISOString() };
});

// Graceful shutdown on Ctrl+C / container stop.
const shutdown = async (signal) => {
  app.log.info(`Received ${signal}, shutting down`);
  await app.close();
  process.exit(0);
};
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));

const start = async () => {
  try {
    await app.listen({ host, port });
  } catch (err) {
    app.log.error(err);
    process.exit(1);
  }
};

start();
