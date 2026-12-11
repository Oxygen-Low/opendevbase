import http from 'node:http';

const server = http.createServer((_req, res) => {
  res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
  res.end('OpenDevBase site online\n');
});
server.listen(Number(process.env.PORT ?? 3000), '127.0.0.1', () => console.log(server.address().port));
