import { makePanel } from './panel.js';

const app = makePanel(process.env.ODB_ORIGIN);
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => app.close());
await app.listen({ host: '127.0.0.1', port: 3100 });