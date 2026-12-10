import os
from flask import Flask, render_template, request, send_file, flash, redirect, url_for
from werkzeug.utils import secure_filename
from google import genai
from google.genai import types
import pysubs2
import io

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "super-secret-key-123")
app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024  # 20MB

# Gemini Client (Render Environment Variable එකෙන් API Key එක ගන්නවා)
client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

# ඔයා ඉල්ලපු වෝටර්මාක් එක
WATERMARK_TEXT = '<font face="Noto Serif Sinhala" color="#00FF00"><i><b>[ dgsubz.netlify.app Sinhala Subtitles ]</b></i></font>'

@app.route('/', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        if 'subtitle' not in request.files:
            flash('කරුණාකර ගොනුවක් තෝරන්න.', 'error')
            return redirect(request.url)
        
        file = request.files['subtitle']
        if file.filename == '':
            flash('කරුණාකර ගොනුවක් තෝරන්න.', 'error')
            return redirect(request.url)

        if file:
            try:
                # 1. ෆයිල් එක කියවා ගැනීම
                content = file.read().decode('utf-8', errors='ignore')
                subs = pysubs2.SSAFile.from_string(content)

                # 2. මුලට වෝටර්මාක් එක එකතු කිරීම (තත්පර 0-10)
                start_watermark = pysubs2.SSAEvent(start=0, end=10000, text=WATERMARK_TEXT)
                subs.insert(0, start_watermark)

                # 3. පරිවර්තනය කළ යුතු පෙළ වෙන් කර ගැනීම (වෝටර්මාක් එක හැර)
                lines_to_translate = [event.text for event in subs if event.text.strip() and WATERMARK_TEXT not in event.text]

                translated_lines = []
                batch_size = 40 # API limit එකට අනුව පොඩි කරලා තියෙනවා
                
                # 4. කොටස් වශයෙන් Gemini API එකට යවා පරිවර්තනය කරගැනීම
                for i in range(0, len(lines_to_translate), batch_size):
                    batch = lines_to_translate[i:i+batch_size]
                    
                    # පිරිසිදුව පේළියෙන් පේළිය පරිවර්තනය කරන්න කියලා AI එකට උපදෙස් දීම
                    prompt = f"""Translate the following subtitles to natural Sinhala.
                    Return ONLY the translated text, line by line. Do not add numbering, quotes, or extra text.
                    If a line is empty, keep it empty.
                    
                    Subtitles:
                    {chr(10).join(batch)}"""
                    
                    response = client.models.generate_content(
                        model='gemini-3.5-flash-lite', # 🚀 අලුත්ම මොඩල් එක
                        contents=prompt,
                        config=types.GenerateContentConfig(temperature=0.2)
                    )
                    
                    # AI එකෙන් එන පිළිතුර පේළි වශයෙන් වෙන් කරගැනීම
                    batch_translated = [line.strip() for line in response.text.strip().split('\n') if line.strip()]
                    translated_lines.extend(batch_translated)

                # 5. පරිවර්තිත පෙළ ආපහු Subtitle එකට ඇතුළත් කිරීම
                line_index = 0
                for event in subs:
                    if event.text.strip() and WATERMARK_TEXT not in event.text and line_index < len(translated_lines):
                        event.text = translated_lines[line_index]
                        line_index += 1

                # 6. අගට වෝටර්මාක් එක එකතු කිරීම (අවසානයට තත්පර 10කට පෙර)
                last_time = max(event.end for event in subs) if subs else 0
                end_watermark = pysubs2.SSAEvent(start=max(0, last_time - 10000), end=last_time, text=WATERMARK_TEXT)
                subs.append(end_watermark)

                # 7. ෆයිල් එක නිවැරදිව සකස් කර යැවීම (StringIO අවුල හරිගස්සලා තියෙනවා)
                srt_content = subs.to_string(format_='srt')
                
                return send_file(
                    io.BytesIO(srt_content.encode('utf-8')),
                    mimetype='text/plain',
                    as_attachment=True,
                    download_name=f"translated_{secure_filename(file.filename)}"
                )

            except Exception as e:
                # එරර් එකක් ආවොත් ඒක වෙබ් එකේ පෙන්නනවා
                flash(f'Error: {str(e)}', 'error')
                return redirect(request.url)

    return render_template('index.html')

if __name__ == '__main__':
    app.run(debug=True)
