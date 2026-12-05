async function aidaFetch(url,options={}) {
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),65000);
  const headers=new Headers(options.headers||{});
  const token=document.querySelector('meta[name="csrf-token"]')?.content;
  if(token && String(options.method||'GET').toUpperCase()!=='GET') headers.set('X-CSRFToken',token);
  try{return await fetch(url,{...options,headers,signal:controller.signal})}
  finally{clearTimeout(timer)}
}

const AidaSpeech = (() => {
  let generation = 0;
  let audio = null;
  let controller = null;
  let objectUrl = null;

  function stop() {
    generation++;

    controller?.abort();
    controller = null;

    if (audio) {
      audio.pause();
      audio.src = '';
      audio = null;
    }

    if (objectUrl) {
      URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }

    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
  }

  function clean(text) {
    return String(text)
      .split(/\n\nSources:/)[0]
      .replace(/https?:\/\/\S+/g, '')
      .replace(/\[\d+\]/g, '')
      .replace(/[*#_`|]/g, ' ')
      .trim();
  }

  async function play(text, locale, status) {
    stop();

    const id = generation;
    const spoken = clean(text);

    if (!spoken) return;

    const language = String(locale || 'en-IN')
      .split('-')[0].toLowerCase();

    status.textContent = 'Generating multilingual voice…';

    controller = new AbortController();
    const currentController = controller;
    const timer = setTimeout(
      () => currentController.abort(),
      30000
    );

    try {
      const token = document.querySelector(
        'meta[name="csrf-token"]'
      )?.content;

      const response = await fetch('/api/speech', {
        method: 'POST',
        signal: currentController.signal,
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': token || ''
        },
        body: JSON.stringify({
          text: spoken,
          language: language
        })
      });

      if (id !== generation) return;

      if (!response.ok) {
        let message = 'Speech generation failed.';

        try {
          const data = await response.json();
          message = data.error || message;
        } catch (_) {}

        throw new Error(message);
      }

      const contentType =
        response.headers.get('content-type') || '';

      if (!contentType.includes('audio')) {
        throw new Error('The speech server did not return audio.');
      }

      const blob = await response.blob();

      if (!blob.size) {
        throw new Error('The speech server returned empty audio.');
      }

      if (id !== generation) return;

      objectUrl = URL.createObjectURL(blob);
      audio = new Audio(objectUrl);

      audio.onplay = () => {
        if (id === generation) {
          status.textContent = 'Reading answer aloud…';
        }
      };

      audio.onended = () => {
        if (id === generation) {
          status.textContent = 'Answer read aloud.';
          stop();
        }
      };

      audio.onerror = () => {
        if (id === generation) {
          status.textContent = 'Audio playback failed.';
        }
      };

      await audio.play();

    } catch (error) {
      if (id === generation) {
        status.textContent =
          error.name === 'AbortError'
            ? 'Audio request timed out. Please try again.'
            : error.name === 'NotAllowedError'
              ? 'Browser blocked audio. Tap Listen again.'
              : error.message;
      }
    } finally {
      clearTimeout(timer);
    }
  }

  return { stop, play };
})();

