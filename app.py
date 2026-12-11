import os
import time
import json
import zipfile
import io
import threading
import queue
from flask import Flask, render_template, request, send_file, Response, jsonify
from werkzeug.utils import secure_filename
from google import genai
from google.genai import types
import pysubs2

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "super-secret-key-123")
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB

# --- API Key Rotation Setup ---
# Render Environment Variables: GEMINI_API_KEYS = key1,key2,key3...
api_keys = [k.strip() for k in os.environ.get("GEMINI_API_KEYS", "").split(",") if k.strip()]
if not api_keys:
    single_key = os.environ.get("GEMINI_API_KEY", "")
    if single_key:
        api_keys = [single_key]

clients = [genai.Client(api_key=key) for key in api_keys if key]
current_key_index = 0
key_lock = threading.Lock()

def get_client():
    global current_key_index
    with key_lock:
        if not clients:
            raise Exception("No API keys configured in Environment Variables.")
        client = clients[current_key_index]
        current_key_index = (current_key_index + 1) % len(clients)
        return client
# ------------------------------

WATERMARK_TEXT = '<font face="Noto Serif Sinhala" color="#00FF00"><i><b>[ dgsubz.netlify.app Sinhala Subtitles ]</b></i></font>'

progress_queues = {}
result_storage = {}

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/translate', methods=['POST'])
def translate():
    files = request.files.getlist('subtitle')
    if not files or files[0].filename == '':
        return jsonify({'error': 'Please select at least one file.'}), 400

    session_id = str(int(time.time() * 1000))
    
    thread = threading.Thread(target=process_files, args=(files, session_id))
    thread.daemon = True
    thread.start()
    
    return jsonify({'session_id': session_id})

def process_files(files, session_id):
    progress_queue = queue.Queue()
    progress_queues[session_id] = progress_queue
    
    results = []
    total_files = len(files)
    processed = 0
    
    for file in files:
        try:
            filename = secure_filename(file.filename)
            content = file.read()
            
            if filename.lower().endswith('.zip'):
                with zipfile.ZipFile(io.BytesIO(content)) as zf:
                    for name in zf.namelist():
                        if name.lower().endswith(('.srt', '.ass', '.ssa')):
                            file_content = zf.read(name).decode('utf-8', errors='ignore')
                            result = translate_subtitle(file_content, name, progress_queue)
                            if result:
                                results.append(result)
            else:
                file_content = content.decode('utf-8', errors='ignore')
                result = translate_subtitle(file_content, filename, progress_queue)
                if result:
                    results.append(result)
            
            processed += 1
            progress_queue.put({'type': 'file_done', 'processed': processed, 'total': total_files})
            
        except Exception as e:
            progress_queue.put({'type': 'error', 'message': str(e)})
    
    if results:
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
            for name, content in results:
                zf.writestr(name, content)
        zip_buffer.seek(0)
        result_storage[session_id] = zip_buffer.getvalue()
        progress_queue.put({'type': 'complete', 'download_url': f'/download/{session_id}'})
    else:
        progress_queue.put({'type': 'error', 'message': 'No subtitles were translated.'})
    
    progress_queue.put(None)

def translate_subtitle(content, filename, progress_queue):
    try:
        subs = pysubs2.SSAFile.from_string(content)
        
        start_watermark = pysubs2.SSAEvent(start=0, end=10000, text=WATERMARK_TEXT)
        subs.insert(0, start_watermark)
        
        lines_to_translate = [event.text for event in subs if event.text.strip() and WATERMARK_TEXT not in event.text]
        
        if not lines_to_translate:
            return None
        
        translated_lines = []
        batch_size = 15  # API load එක අඩු කරන්න පොඩි කරලා තියෙනවා
        
        for i in range(0, len(lines_to_translate), batch_size):
            batch = lines_to_translate[i:i+batch_size]
            
            # AI එකට දෙන දැඩි උපදෙස් (Singlish එන එක නවත්තන්න)
            prompt = f"""You are a professional Sinhala subtitle translator.
            Translate the following subtitles to natural Sinhala.
            
            CRITICAL RULES:
            1. You MUST output in Sinhala Unicode characters (e.g., මොකද කරන්නේ). 
            2. Do NOT use English letters to write Sinhala (No Singlish). 
            3. Return ONLY the translated text, line by line. Do not add numbering, quotes, or extra text.
            4. Maintain exactly the same number of lines as the input. If a line is empty, keep it empty.
            
            Subtitles:
            {chr(10).join(batch)}"""
            
            max_retries = 5
            batch_translated = []
            
            for attempt in range(max_retries):
                try:
                    client = get_client()
                    response = client.models.generate_content(
                        model='gemini-3.5-flash-lite',
                        contents=prompt,
                        config=types.GenerateContentConfig(temperature=0.1) # temperature අඩු කළා නිවැරදි උත්තරයට
                    )
                    batch_translated = [line.strip() for line in response.text.strip().split('\n') if line.strip()]
                    
                    # AI එකෙන් වැඩිපුර පේළි එව්වොත් කපන්න
                    if len(batch_translated) > len(batch):
                        batch_translated = batch_translated[:len(batch)]
                    # අඩුවෙන් එව්වොත් හිස් ඒවා දාන්න
                    while len(batch_translated) < len(batch):
                        batch_translated.append("")
                        
                    translated_lines.extend(batch_translated)
                    break
                except Exception as e:
                    if attempt == max_retries - 1:
                        # 5 පාරක් ට්‍රයි කරලත් බැරි නම් ඒ ටික එහෙම්මම තියන්න
                        translated_lines.extend(batch)
                        break
                    wait_time = (2 ** attempt) + 1
                    time.sleep(wait_time)
            
            # Live Preview එකට වචන ටික යවනවා
            progress_queue.put({
                'type': 'progress',
                'translated': len(translated_lines),
                'total': len(lines_to_translate),
                'file': filename,
                'original_batch': batch,
                'translated_batch': batch_translated
            })
        
        line_index = 0
        for event in subs:
            if event.text.strip() and WATERMARK_TEXT not in event.text and line_index < len(translated_lines):
                event.text = translated_lines[line_index]
                line_index += 1
        
        last_time = max(event.end for event in subs) if subs else 0
        end_watermark = pysubs2.SSAEvent(start=max(0, last_time - 10000), end=last_time, text=WATERMARK_TEXT)
        subs.append(end_watermark)
        
        srt_content = subs.to_string(format_='srt')
        base_name = os.path.splitext(filename)[0]
        return (f"translated_{base_name}.srt", srt_content)
        
    except Exception as e:
        progress_queue.put({'type': 'error', 'message': f'Error translating {filename}: {str(e)}'})
        return None

@app.route('/progress/<session_id>')
def progress(session_id):
    def generate():
        q = progress_queues.get(session_id)
        if not q:
            yield f"data: {json.dumps({'error': 'Session not found'})}\n\n"
            return
        
        while True:
            try:
                item = q.get(timeout=60)
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
            except queue.Empty:
                yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"
        
        progress_queues.pop(session_id, None)
    
    return Response(generate(), mimetype='text/event-stream')

@app.route('/download/<session_id>')
def download(session_id):
    zip_data = result_storage.pop(session_id, None)
    if not zip_data:
        return "Download not found or expired.", 404
    return send_file(
        io.BytesIO(zip_data),
        mimetype='application/zip',
        as_attachment=True,
        download_name='translated_subtitles.zip'
    )

if __name__ == '__main__':
    app.run(debug=True)
