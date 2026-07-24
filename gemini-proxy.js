export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    // 1. 将请求的目标主机更改为 Google Gemini API 官方域名
    url.host = 'generativelanguage.googleapis.com';

    // 2. 构建新的请求头，保留原请求的大部分 Header
    const newHeaders = new Headers(request.headers);
    newHeaders.set('Host', 'generativelanguage.googleapis.com');

    // 3. 构造转发请求
    const modifiedRequest = new Request(url.toString(), {
      method: request.method,
      headers: newHeaders,
      body: request.body,
      redirect: 'follow'
    });

    try {
      // 4. 发起网络请求并获取响应
      const response = await fetch(modifiedRequest);

      # 5. 补充 CORS 跨域头，防止本地前端或 Agent 调用时触发跨域阻拦
      const newResponseHeaders = new Headers(response.headers);
      newResponseHeaders.set('Access-Control-Allow-Origin', '*');
      newResponseHeaders.set('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS');
      newResponseHeaders.set('Access-Control-Allow-Headers', '*');

      return new Response(response.body, {
        status: response.status,
        statusText: response.statusText,
        headers: newResponseHeaders
      });
    } catch (err) {
      return new Response(JSON.stringify({ error: err.message }), {
        status: 500,
        headers: { 'Content-Type': 'application/json' }
      });
    }
  }
};