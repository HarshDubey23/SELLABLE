
import assert from 'node:assert/strict';
import {Sellable} from './dist/index.js';

const originalFetch = globalThis.fetch;

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {'Content-Type': 'application/json'},
  });
}

async function runWithFetch(responses, callback) {
  let index = 0;

  globalThis.fetch = async () => {
    if (index >= responses.length) {
      throw new Error('Unexpected fetch request');
    }

    return responses[index++];
  };

  try {
    await callback();
    assert.equal(index, responses.length, 'Not all mocked responses were consumed');
  } finally {
    globalThis.fetch = originalFetch;
  }
}

async function runWithFailingFetch(error, callback) {
  globalThis.fetch = async () => {
    throw error;
  };

  try {
    await callback();
  } finally {
    globalThis.fetch = originalFetch;
  }
}

function initializationResponses() {
  return [
    jsonResponse({
      jsonrpc: '2.0',
      id: 1,
      result: {},
    }),
    new Response(null, {status: 204}),
  ];
}

async function connectAndCall(response, callback) {
  await runWithFetch(
    [...initializationResponses(), response],
    async () => {
      const client = await Sellable.connect('test-token');
      await callback(client);
    },
  );
}

// Test 1: HTML response with HTTP 200.
await connectAndCall(
  new Response('<html>SECRET_HTML_BODY</html>', {
    status: 200,
    headers: {'Content-Type': 'text/html'},
  }),
  async client => {
    await assert.rejects(
      client.call('list_missions'),
      error => {
        assert.equal(error.message, 'Invalid merchant response');
        assert.equal(error.message.includes('SECRET_HTML_BODY'), false);
        return true;
      },
    );
  },
);

// Test 2: Valid JSON but missing structuredContent.
await connectAndCall(
  jsonResponse({
    jsonrpc: '2.0',
    id: 2,
    result: {
      content: [],
    },
  }),
  async client => {
    await assert.rejects(
      client.call('list_missions'),
      {message: 'Invalid merchant response'},
    );
  },
);

// Test 3: Invalid response shapes.
const invalidResponseCases = [
  {
    name: 'null JSON envelope',
    body: null,
  },
  {
    name: 'array JSON envelope',
    body: [],
  },
  {
    name: 'mismatched response ID',
    body: {
      jsonrpc: '2.0',
      id: 999,
      result: {
        structuredContent: {missions: []},
      },
    },
  },
  {
    name: 'null structuredContent',
    body: {
      jsonrpc: '2.0',
      id: 2,
      result: {
        structuredContent: null,
      },
    },
  },
  {
    name: 'array structuredContent',
    body: {
      jsonrpc: '2.0',
      id: 2,
      result: {
        structuredContent: [],
      },
    },
  },
  {
    name: 'primitive structuredContent',
    body: {
      jsonrpc: '2.0',
      id: 2,
      result: {
        structuredContent: 'invalid',
      },
    },
  },
];

for (const {name, body} of invalidResponseCases) {
  await connectAndCall(
    jsonResponse(body),
    async client => {
      await assert.rejects(
        client.call('list_missions'),
        error => {
          assert.equal(
            error.message,
            'Invalid merchant response',
            `Unexpected error for ${name}`,
          );
          return true;
        },
      );
    },
  );
}

// Test 4: Intentional merchant errors must remain unchanged.
await connectAndCall(
  jsonResponse({
    jsonrpc: '2.0',
    id: 2,
    result: {
      isError: true,
      structuredContent: {
        error: 'unknown tool: missing_tool',
      },
      content: [
        {
          type: 'text',
          text: 'unknown tool: missing_tool',
        },
      ],
    },
  }),
  async client => {
    await assert.rejects(
      client.call('missing_tool'),
      {message: 'unknown tool: missing_tool'},
    );
  },
);

// Test 5: HTTP 401 must remain an HTTP error.
await connectAndCall(
  new Response('Unauthorized', {status: 401}),
  async client => {
    await assert.rejects(
      client.call('list_missions'),
      {message: 'HTTP 401'},
    );
  },
);

// Test 6: Valid structured response must continue working.
await connectAndCall(
  jsonResponse({
    jsonrpc: '2.0',
    id: 2,
    result: {
      structuredContent: {
        missions: [],
      },
    },
  }),
  async client => {
    assert.deepEqual(
      await client.call('list_missions'),
      {missions: []},
    );
  },
);

// Test 7: A refused connection must say that no merchant service is running.
const refusedError = new TypeError('fetch failed', {
  cause: Object.assign(new Error('connect ECONNREFUSED 127.0.0.1:8799'), {code: 'ECONNREFUSED'}),
});

await runWithFailingFetch(refusedError, async () => {
  await assert.rejects(
    Sellable.connect('SECRET_TOKEN', 'http://127.0.0.1:8799/mcp'),
    error => {
      assert.equal(
        error.message,
        'No merchant service is running at http://127.0.0.1:8799/mcp. Start sellable-merchant and try again.',
      );
      assert.equal(error.cause, refusedError);
      assert.equal(error.message.includes('SECRET_TOKEN'), false);
      return true;
    },
  );
});

// Test 8: A timeout must remain the original error.
const timeoutError = new DOMException('The operation was aborted due to timeout', 'TimeoutError');

await runWithFailingFetch(timeoutError, async () => {
  await assert.rejects(
    Sellable.connect('test-token'),
    error => {
      assert.equal(error, timeoutError);
      return true;
    },
  );
});

// Test 9: A connection reset must remain the original error.
const resetError = new TypeError('fetch failed', {
  cause: Object.assign(new Error('read ECONNRESET'), {code: 'ECONNRESET'}),
});

await runWithFailingFetch(resetError, async () => {
  await assert.rejects(
    Sellable.connect('test-token'),
    error => {
      assert.equal(error, resetError);
      return true;
    },
  );
});

console.log('All TypeScript SDK unit tests passed.');
