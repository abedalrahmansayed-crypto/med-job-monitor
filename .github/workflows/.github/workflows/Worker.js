
export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("Medipol bot webhook is running.", {
        status: 200
      });
    }

    const secret = request.headers.get(
      "X-Telegram-Bot-Api-Secret-Token"
    );

    if (
      !env.TELEGRAM_WEBHOOK_SECRET ||
      secret !== env.TELEGRAM_WEBHOOK_SECRET
    ) {
      return new Response("Unauthorized", { status: 401 });
    }

    let update;

    try {
      update = await request.json();
    } catch {
      return new Response("Bad request", { status: 400 });
    }

    const message = update.message || update.edited_message;

    if (!message || !message.text || !message.chat) {
      return new Response("Ignored", { status: 200 });
    }

    const chatId = String(message.chat.id);

    if (chatId !== String(env.TELEGRAM_CHAT_ID)) {
      return new Response("Forbidden", { status: 403 });
    }

    const command = message.text.trim().toLowerCase().split(/\s+/)[0];

    if (command !== "/check" && command !== "check") {
      return new Response("Ignored", { status: 200 });
    }

    const api =
      `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`;

    await fetch(api, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: env.TELEGRAM_CHAT_ID,
        text: "⏳ Manual Medipol check started. Results will arrive when scanning finishes.",
        disable_web_page_preview: true
      })
    });

    const dispatch = await fetch(
      `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}/dispatches`,
      {
        method: "POST",
        headers: {
          "Accept": "application/vnd.github+json",
          "Authorization": `Bearer ${env.GITHUB_TOKEN}`,
          "X-GitHub-Api-Version": "2022-11-28",
          "Content-Type": "application/json",
          "User-Agent": "Medipol-Job-Monitor"
        },
        body: JSON.stringify({
          event_type: "telegram_check"
        })
      }
    );

    if (!dispatch.ok) {
      const details = await dispatch.text();

      await fetch(api, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chat_id: env.TELEGRAM_CHAT_ID,
          text: `❌ Could not start scan. GitHub response: ${dispatch.status}\n${details.slice(0, 700)}`
        })
      });

      return new Response("GitHub dispatch failed", {
        status: 502
      });
    }

    return new Response("Check dispatched", { status: 200 });
  }
};
