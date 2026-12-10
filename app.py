import os
from flask import Flask, render_template, request, send_file, flash, redirect, url_for
from werkzeug.utils import secure_filename
from google import genai
from google.genai import types
import pysubs2
import io

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "super-secret-key-123")
app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024  # උපරිම 20MB

# Gemini Client එක initialize කිරීම
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

WATERMARK_TEXT = '<font face="Noto Serif Sinhala" color="#00FF00"><i><b>[ dgsubz.netlify.app Sinhala Subtitles ]</b></i></font>'

@app.route('/', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        if 'subtitle' not in request.files:
            flash('ගොනුවක් තෝරන්න.', 'error')
            return redirect(request.url)
        
        file = request.files['subtitle']
        if file.filename == '':
            flash('ගොනුවක් තෝරන්න.', 'error')
            return redirect(request.url)

        if file:
            try:
                # 1. ගොනුව කියවා ගැනීම
                content = file.read().decode('utf-8', errors='ignore')
                subs = pysubs2.SSAFile.from_string(content)

                # 2. පරිවර්තනය සඳහා අවශ්‍ය පෙළ එකතු කිරීම
                lines_to_translate = [event.text for event in subs if event.text.strip()]

                # 3. Gemini API හරහා පරිවර්තනය කිරීම
                prompt = f"""Translate the following subtitles to natural Sinhala.
                Return ONLY the translated text, line by line. Do not add numbering or extra text.
                
                Subtitles:
                {chr(10).join(lines_to_translate)}"""
                
                response = client.models.generate_content(
                    model='gemini-2.5-flash',
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.3)
                )
                translated_lines = [line.strip() for line in response.text.strip().split('\n') if line.strip()]

                # 4. පරිවර්තිත පෙළ නැවත Subtitle ගොනුවට ඇතුළත් කිරීම
                for i, event in enumerate(subs):
                    if event.text.strip() and i < len(translated_lines):
                        event.text = translated_lines[i]

                # 5. අගට සහ මුලට Watermark එක එකතු කිරීම
                _add_watermark(subs)

                # 6. අලුත් ගොනුව සකස් කර යැවීම
                output_stream = io.StringIO()
                subs.save(output_stream, format_='srt')
                output_stream.seek(0)
                
                return send_file(
                    io.BytesIO(output_stream.getvalue().encode('utf-8')),
                    mimetype='text/plain',
                    as_attachment=True,
                    download_name=f"translated_{secure_filename(file.filename)}"
                )

            except Exception as e:
                flash(f'දෝෂයක් සිදුවිය: {str(e)}', 'error')
                return redirect(request.url)

    return render_template('index.html')

def _add_watermark(subs):
    if not subs: return
    
    # ආරම්භයේ Watermark එක (තත්පර 10ක්)
    start_watermark = pysubs2.SSAEvent(
        start=0, end=10000, 
        text=WATERMARK_TEXT
    )
    subs.insert(0, start_watermark)
    
    # අවසානයට පෙර Watermark එක (අවසානයට තත්පර 10කට පෙර සිට)
    last_time = max(event.end for event in subs) if subs else 0
    end_watermark = pysubs2.SSAEvent(
        start=max(0, last_time - 10000), end=last_time, 
        text=WATERMARK_TEXT
    )
    subs.append(end_watermark)

if __name__ == '__main__':
    app.run(debug=True)
