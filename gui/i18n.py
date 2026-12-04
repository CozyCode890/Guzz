"""
i18n.py
Bang dich VI/EN cho GUI (cach lam cua GoogleAITranscribe). Moi trang tu dang ky
ham doi chu cua minh vao translator.retranslate de cap nhat lai khi doi ngon ngu,
khong can khoi dong lai.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

current_language = "vi"

_TABLE = {
    "app_title": ("Guzz", "Guzz"),
    "lang_vi": ("Tiếng Việt", "Tiếng Việt"),
    "lang_en": ("English", "English"),

    "nav_convert": ("Chuyển đổi", "Transcribe"),
    "nav_audio": ("Âm thanh, video & cắt đoạn", "Audio, video & chunks"),
    "nav_google": ("Google AI Studio", "Google AI Studio"),
    "nav_speakers": ("Phân biệt người nói", "Speaker recognition"),
    "nav_usage": ("Hạn mức & lượt dùng", "Quota & usage"),
    "nav_logs": ("Nhật ký hoạt động", "Logs"),
    "nav_settings": ("Cài đặt", "Settings"),

    "common_save": ("Lưu cài đặt", "Save"),
    "common_browse": ("Chọn...", "Browse..."),
    "common_saved": ("Đã lưu cài đặt thành công.", "Settings saved successfully."),
    "common_on": ("Bật", "On"),
    "common_off": ("Tắt", "Off"),
    "common_cancel": ("Hủy bỏ", "Cancel"),
    "common_restore_default": ("Khôi phục mặc định", "Restore defaults"),

    # ------------------------------------------------------------ chuyen doi
    "conv_title": ("Chuyển âm thanh thành văn bản", "Transcribe audio & video"),
    "conv_subtitle": (
        "Thêm hoặc kéo thả tệp âm thanh/video vào danh sách rồi nhấn Bắt đầu. Bản chép lời được lưu cùng thư mục với "
        "tệp gốc nếu để trống ô \"Thư mục lưu kết quả\".",
        "Add or drop audio and video files, then click Start. Transcripts are saved next to each source file when "
        "\"Save transcripts to\" is left empty.",
    ),
    "conv_files": ("Danh sách tệp cần xử lý", "Files to process"),
    "conv_total": ("Tổng cộng {0} tệp · {1}", "{0} files · {1}"),
    "conv_btn_add_files": ("Thêm tệp", "Add files"),
    "conv_btn_add_folder": ("Thêm thư mục", "Add folder"),
    "conv_btn_remove": ("Xóa tệp đã chọn", "Remove selected"),
    "conv_btn_clear_done": ("Xóa các tệp đã hoàn thành", "Clear completed"),
    "conv_btn_clear_all": ("Xóa toàn bộ danh sách", "Clear all"),
    "conv_drop_hint": ("Kéo thả tệp âm thanh, video hoặc thư mục vào đây, hoặc nhấn Thêm tệp.",
                       "Drag and drop audio files, video files or folders here, or click Add files."),
    "conv_drop_formats": ("Định dạng hỗ trợ: {0}", "Supported formats: {0}"),
    "conv_filter_audio": ("Tệp âm thanh", "Audio files"),
    "conv_filter_video": ("Tệp video", "Video files"),
    "conv_filter_media": ("Tất cả âm thanh & video", "Audio & video files"),
    "conv_filter_all": ("Tất cả định dạng", "All files"),
    "conv_no_new_files": ("Không tìm thấy tệp mới hợp lệ (tệp đã có trong danh sách hoặc không đúng định dạng).",
                          "No new valid files found (already in the queue or an unsupported format)."),
    "conv_col_file": ("Tên tệp", "File name"),
    "conv_col_duration": ("Thời lượng", "Duration"),
    "conv_col_status": ("Trạng thái", "Status"),
    "conv_col_progress": ("Tiến độ", "Progress"),
    "conv_col_result": ("Bản chép lời", "Transcript"),
    "conv_save_to": ("Thư mục lưu kết quả", "Save transcripts to"),
    "conv_save_to_placeholder": ("Để trống = lưu cùng thư mục với tệp gốc",
                                 "Leave empty to save next to the source file"),
    "conv_quick_denoise": ("Lọc tạp âm", "Noise reduction"),
    "conv_quick_trim": ("Bỏ khoảng lặng", "Remove silence"),
    "conv_quick_speakers": ("Phân biệt người nói", "Speaker recognition"),
    "conv_quick_preset": ("Preset âm thanh", "Audio preset"),
    "conv_summary": ("Model: {0}  ·  Bộ lọc âm thanh: {1}  ·  Mỗi đoạn {2} phút",
                     "Model: {0}  ·  Audio preset: {1}  ·  {2} min per chunk"),
    "conv_summary_no_runtime": ("chưa cài môi trường phân biệt người nói",
                                "speaker recognition runtime not installed"),
    "conv_btn_start": ("Bắt đầu", "Start"),
    "conv_btn_stop": ("Dừng", "Stop"),
    "conv_activity": ("Hoạt động", "Activity"),
    "conv_status_waiting": ("Đang chờ xử lý", "Waiting"),
    "conv_status_running": ("Đang chuyển đổi", "Processing"),
    "conv_status_done": ("Hoàn thành", "Completed"),
    "conv_status_skipped": ("Đã bỏ qua (đã có bản chép lời)", "Skipped (transcript exists)"),
    "conv_status_skipped_no_audio": ("Đã bỏ qua (video không có luồng âm thanh)",
                                     "Skipped (video has no audio track)"),
    "conv_status_error": ("Xảy ra lỗi", "Error"),
    "conv_status_stopped": ("Đã dừng — nhấn Bắt đầu để tiếp tục", "Stopped — click Start to resume"),
    "conv_stage_prepare": ("Đang chuẩn bị", "Preparing"),
    "conv_stage_clean": ("Đang làm sạch âm thanh ({0}/6)", "Cleaning audio ({0}/6)"),
    "conv_stage_clean_short": ("Đang làm sạch âm thanh", "Cleaning audio"),
    "conv_stage_diarize": ("Đang phân tích giọng nói", "Analyzing speakers"),
    "conv_stage_transcribe": ("Đang chép lời đoạn {0}/{1}", "Transcribing chunk {0}/{1}"),
    "conv_stage_transcribe_model": ("Đang chép lời đoạn {0}/{1} · {2}", "Transcribing chunk {0}/{1} · {2}"),
    "conv_model": ("Model AI", "AI model"),
    "conv_summary_fallback": ("dự phòng: {0}", "fallback: {0}"),
    "conv_constraint": ("Chưa thể bắt đầu: {0}", "Cannot start: {0}"),
    "conv_all_locked": (
        "Tất cả các model phù hợp đều đang tạm khóa: {0}. Vui lòng chọn model khác, thêm model dự phòng hoặc mở khóa "
        "tại trang \"Hạn mức & lượt dùng\".",
        "All compatible models are temporarily locked: {0}. Please choose another model, add a fallback model, or "
        "unlock one on the \"Quota & usage\" page.",
    ),
    "conv_go_usage": ("Xem trang Hạn mức", "View Quota page"),
    "conv_stage_merge": ("Đang hoàn thiện bản chép lời", "Finalizing transcript"),
    "diar_step_segmentation": ("phân đoạn", "segmentation"),
    "diar_step_speaker_counting": ("đếm người nói", "counting speakers"),
    "diar_step_embeddings": ("đặc trưng giọng", "voice embeddings"),
    "diar_step_discrete_diarization": ("gán nhãn", "labeling"),
    "conv_progress": ("Tệp {0}/{1}: {2} — {3} ({4}%)", "File {0}/{1}: {2} — {3} ({4}%)"),
    "conv_stopping": ("Đang dừng an toàn... (chờ bước hiện tại lưu xong)",
                      "Stopping... (waiting for the current step to finish)"),
    "conv_done_summary": ("Hoàn thành hàng đợi: {0} tệp thành công, {1} tệp gặp lỗi.",
                          "Queue completed: {0} succeeded, {1} failed."),
    "conv_stopped_summary": ("Đã dừng: {0} tệp hoàn thành, {1} tệp gặp lỗi. Nhấn Bắt đầu để tiếp tục xử lý.",
                             "Stopped: {0} completed, {1} failed. Click Start to resume."),
    "conv_nothing_to_do": (
        "Không có tệp nào đang chờ. Vui lòng thêm tệp mới, hoặc nhấn chuột phải vào một tệp đã xong rồi chọn \"Xử lý "
        "lại tệp này\".",
        "No files are waiting. Please add more files, or right-click a finished file and choose \"Reprocess file\".",
    ),
    "conv_no_key": ("Chưa thiết lập API key của Google AI Studio.", "Google AI Studio API key is missing."),
    "conv_go_google": ("Cài đặt API key", "Enter API key"),
    "conv_no_runtime": (
        "Cách phân biệt người nói đã chọn cần bộ máy nhận diện trên máy, nhưng bộ máy này chưa sẵn sàng.",
        "The selected speaker recognition method needs the on-device diarization engine, which is not ready.",
    ),
    "conv_go_speakers": ("Mở trang Phân biệt người nói", "Open Speaker recognition page"),
    "conv_menu_open_result": ("Mở bản chép lời", "Open transcript"),
    "conv_menu_open_folder": ("Mở thư mục chứa tệp", "Open containing folder"),
    "conv_menu_play": ("Mở tệp âm thanh/video gốc", "Open source file"),
    "conv_menu_redo": ("Xử lý lại tệp này", "Reprocess file"),
    "conv_menu_remove": ("Xóa khỏi danh sách", "Remove from list"),
    "notify_done": ("Đã xong: {0} tệp thành công, {1} tệp gặp lỗi.", "Finished: {0} succeeded, {1} failed."),

    "close_title": ("Đang trong quá trình xử lý", "Transcription in progress"),
    "close_body": (
        "Đóng ứng dụng bây giờ sẽ dừng tệp đang xử lý. Các đoạn đã chép lời xong vẫn được lưu lại để lần sau chạy "
        "tiếp. Bạn có chắc muốn thoát?",
        "Quitting now stops the file being processed. Finished chunks are kept, so the next run picks up where it "
        "left off. Are you sure you want to quit?",
    ),
    "close_yes": ("Dừng và thoát", "Stop and quit"),
    "restart_busy": ("Quá trình chuyển đổi đang chạy. Vui lòng nhấn Dừng trước khi khởi động lại.",
                     "A conversion is running. Please stop it before restarting."),

    # ------------------------------------------------------------ am thanh (GoogleAITranscribe)
    "audio_title": ("Âm thanh, video & cắt đoạn", "Audio, video & chunks"),
    "audio_clean_section": ("Xử lý âm thanh trước khi chép lời", "Audio pre-processing & enhancement"),
    "audio_denoise": ("Lọc tạp âm và giảm tiếng ồn nền", "Noise reduction & background filtering"),
    "audio_trim": ("Loại bỏ khoảng lặng kéo dài", "Remove long silent intervals"),
    "audio_trim_hint": (
        "Loại bỏ khoảng lặng giúp gửi tệp nhanh hơn và tiết kiệm dung lượng. Mốc thời gian trong bản chép lời luôn "
        "được đồng bộ chính xác theo tệp gốc.",
        "Removing silences speeds up processing and reduces upload size. Timestamps in the transcript are always "
        "synchronized with the original audio.",
    ),
    "audio_preset_near_lecturer": ("Thu âm cự ly gần", "Close-range recording"),
    "audio_preset_near_speaker": ("Thu qua loa phát thanh", "Recorded through speakers"),
    "audio_preset_moving": ("Người nói di chuyển", "Moving speaker"),
    "audio_preset_speakers_around": ("Hội trường đông người", "Conference hall"),
    "audio_preset_custom": ("Cấu hình thủ công", "Custom parameters"),
    "audio_preset_hint": (
        "Các bộ thông số được tinh chỉnh sẵn cho từng môi trường thu âm. Riêng “Hội trường đông người” bật thêm bước "
        "giảm tiếng ồn đột ngột (tiếng va đập, ho, kéo ghế). Tắt tuỳ chọn xoá thư mục tạm khi xong trong Cài đặt để "
        "nghe thử các đoạn đã lọc rồi chỉnh lại nếu cần.",
        "Presets tuned for common recording environments. “Conference hall” adds a step that suppresses sudden loud "
        "noises (desk knocks, coughs, scraping chairs). Turn off deleting each file's temp folder in Settings to "
        "listen to the cleaned chunks and fine-tune.",
    ),
    "audio_advanced": ("Thông số nâng cao", "Advanced parameters"),
    "audio_target_dbfs": ("Âm lượng mục tiêu (dBFS)", "Target loudness (dBFS)"),
    "audio_silence_offset": ("Ngưỡng im lặng (dB dưới mức trung bình)", "Silence threshold (dB below average)"),
    "audio_min_silence": ("Độ dài khoảng lặng tối thiểu (ms)", "Minimum silence length (ms)"),
    "audio_keep_silence": ("Khoảng đệm giữ lại hai đầu câu (ms)", "Keep-silence padding (ms)"),
    "audio_noise_sample": ("Cửa sổ ước lượng tiếng ồn (giây)", "Noise estimation window (s)"),
    "audio_bandpass_low": ("Lọc dải tần — ngưỡng dưới (Hz)", "Band-pass — low cutoff (Hz)"),
    "audio_bandpass_high": ("Lọc dải tần — ngưỡng trên (Hz)", "Band-pass — high cutoff (Hz)"),
    "audio_prop_decrease": ("Mức giảm tiếng ồn nền (0-1)", "Noise reduction ratio (0-1)"),
    "audio_level_window": ("Cửa sổ cân bằng độ to (giây, 0 = tắt)", "Loudness leveling window (s, 0 = off)"),
    "audio_transient": ("Giảm tiếng ồn đột ngột (dB trên mức thông thường, 0 = tắt)",
                        "Suppress sudden loud noises (dB above baseline, 0 = off)"),
    "audio_resample": ("Tần số lấy mẫu (Hz)", "Sample rate (Hz)"),
    "audio_chunk_section": ("Phân đoạn âm thanh", "Audio chunking"),
    "audio_chunk_minutes": ("Độ dài mỗi phân đoạn (phút)", "Duration per chunk (minutes)"),
    "audio_chunk_search": ("Tìm khoảng lặng gần điểm cắt (± giây)", "Silence search window near cut (± s)"),
    "audio_chunk_last_min": ("Tự động gộp đoạn cuối nếu ngắn hơn (giây)", "Merge final chunk if shorter than (s)"),
    "audio_chunk_format": ("Định dạng tệp phân đoạn", "Chunk audio format"),
    "audio_chunk_hint": (
        "App không cắt đúng mốc thời gian mà tìm chỗ lặng nhất quanh đó, để không cắt ngang một từ. Khi phân biệt "
        "người nói bằng model *-transcribe, mỗi đoạn dài tối đa 30 phút.",
        "Chunks are cut at the quietest point near each mark so no word is split. With speaker recognition on a "
        "*-transcribe model, a chunk can be at most 30 minutes.",
    ),

    # ------------------------------------------------------------ video
    "video_section": ("Xử lý tệp video", "Video file processing"),
    "video_section_hint": (
        "Video được xử lý tương tự tệp âm thanh: ứng dụng tự động trích xuất luồng âm thanh rồi chạy tiếp các bước "
        "làm sạch, phân đoạn và chép lời ở trên. Bạn có thể kéo thả cả video lẫn âm thanh vào cùng một danh sách.",
        "Video files are processed just like audio: the app extracts the audio track, then runs the clean-up, "
        "chunking and transcription above. You can queue video and audio files together.",
    ),
    "video_accept": ("Hỗ trợ tệp video", "Accept video files"),
    "video_accept_hint": ("Nếu tắt, ứng dụng sẽ bỏ qua các tệp video và chỉ nhận tệp âm thanh.",
                          "When disabled, dropped video files are ignored and only audio files are accepted."),
    "video_track": ("Luồng âm thanh sẽ dùng", "Audio track to use"),
    "video_track_auto": ("Tự động (luồng đầu tiên)", "Automatic (first audio track)"),
    "video_track_n": ("Luồng {0}", "Track {0}"),
    "video_track_hint": (
        "Video quay hội thảo thường có nhiều luồng âm thanh riêng biệt (micro cài áo, micro phòng, tiếng máy quay). "
        "Chọn đúng luồng chính thì bản chép lời mới không dính tiếng ồn của luồng kia.",
        "Videos often contain multiple audio tracks (lapel mic, room mic, camera sound). Selecting the correct track "
        "ensures the cleanest transcription result.",
    ),
    "video_extract_first": ("Trích xuất âm thanh sang tệp tạm trước khi xử lý",
                            "Extract audio to a temporary file before processing"),
    "video_extract_first_hint": (
        "Nên bật: trích xuất trước giúp xử lý nhanh hơn nhiều, tránh phải giải mã lại luồng hình của video nặng hàng "
        "GB ở mỗi bước. Tắt thì đỡ tốn chỗ trong thư mục tạm nhưng chậm hơn.",
        "Recommended: pre-extracting the audio is much faster, as it avoids re-decoding the frames of a "
        "gigabyte-sized video at every step. Turning it off saves temp space but is slower.",
    ),
    "video_extract_format": ("Định dạng âm thanh trích xuất", "Extracted audio format"),
    "video_save_extracted": ("Lưu bản sao tệp âm thanh trích xuất (.am_thanh)",
                             "Keep a copy of the extracted audio (.am_thanh)"),
    "video_save_extracted_hint": (
        "Tệp âm thanh được lưu cạnh bản chép lời để tiện nghe lại mà không cần mở cả video nặng.",
        "Saved alongside the transcript for quick listening without loading the heavy video file.",
    ),
    "video_skip_silent": ("Bỏ qua video không có âm thanh", "Skip videos without audio"),
    "video_skip_silent_hint": ("Nếu tắt, những video đó sẽ bị báo lỗi thay vì bỏ qua.",
                               "When disabled, such videos are reported as errors instead of skipped."),
    "video_ext": ("Đuôi tệp video được nhận", "Accepted video extensions"),

    # ------------------------------------------------------------ google
    "google_title": ("Google AI Studio", "Google AI Studio"),
    "google_key_section": ("API key", "API key"),
    "google_key_hint": (
        "API key được lưu riêng trong hồ sơ Windows của bạn ({0}), không nằm trong config.txt. Nếu chưa nhập, app sẽ "
        "dùng lại key của GoogleAITranscribe (nếu có).",
        "The API key is stored in your Windows profile ({0}), not in config.txt. If you do not enter one, the app "
        "reuses GoogleAITranscribe's key when available.",
    ),
    "google_key_placeholder": ("Dán API key vào đây", "Paste your API key here"),
    "google_link_get_key": ("Lấy API key", "Get an API key"),
    "google_key_status_none": ("Chưa có API key.", "No API key yet."),
    "google_key_status_file": ("Đang dùng key {0} (đã lưu trong app).", "Using key {0} (saved in the app)."),
    "google_key_status_gait": ("Đang dùng key {0} của GoogleAITranscribe.", "Using GoogleAITranscribe's key {0}."),
    "google_key_status_env": ("Đang dùng key {0} từ biến môi trường {1}.",
                              "Using key {0} from the {1} environment variable."),
    "google_btn_save_key": ("Lưu key", "Save key"),
    "google_btn_delete_key": ("Xóa key đã lưu", "Delete saved key"),
    "google_btn_check": ("Kiểm tra kết nối", "Test connection"),
    "google_key_saved": ("Đã lưu API key.", "API key saved."),
    "google_key_deleted": ("Đã xóa API key đã lưu.", "Saved API key deleted."),
    "google_checking": ("Đang kiểm tra...", "Checking..."),
    "google_check_ok": ("Kết nối thành công. Key này dùng được {0} model.",
                        "Connected. This key can use {0} models."),
    "google_check_model_missing": (
        "Kết nối thành công, nhưng không thấy model \"{0}\" trong danh sách model của key này.",
        "Connected, but model \"{0}\" is not in this key's model list.",
    ),
    "google_check_fail": ("Không kết nối được", "Connection failed"),
    "google_model_section": ("Model AI", "AI model"),
    "google_model": ("Model chính", "Main model"),
    "google_model_hint": (
        "gemini-3.5-transcribe là model chuyên chép lời (chỉ nhận âm thanh, không dùng prompt). Các model đa năng như "
        "gemini-3.8-flash sẽ dùng prompt bên dưới. Nhấn \"Kiểm tra kết nối\" để nạp danh sách model mà key của bạn "
        "dùng được.",
        "gemini-3.5-transcribe is a dedicated transcription model (audio only, no prompt). General models such as "
        "gemini-3.8-flash use the prompt below. Click \"Test connection\" to load the models your key can use.",
    ),
    "google_model_locked": ("Model {0} đang {1}. Hãy chọn model khác hoặc mở khóa tại trang Hạn mức & lượt dùng.",
                            "Model {0} is {1}. Choose another model or unlock it on the Quota & usage page."),
    "google_model_locked_note": ("⚠ Model này đang {0}.", "⚠ This model is {0}."),
    "google_fallback_section": ("Tự động chuyển model dự phòng", "Automatic model switching"),
    "google_fallback_hint": (
        "Khi model đang dùng hết hạn mức (429), quá tải (\"high demand\"), bị bộ lọc của Google chặn (\"Input "
        "blocked\") hoặc không tồn tại, app sẽ gửi đoạn đó cho model dự phòng thay vì báo lỗi cả tệp. Model đã hết "
        "hạn mức trong ngày sẽ bị khóa (không chọn được) cho tới khi Google tính lại.",
        "When the current model runs out of quota (429), is overloaded (\"high demand\"), is blocked by Google's "
        "filters (\"Input blocked\") or does not exist, the app sends that chunk to a fallback model instead of "
        "failing the whole file. A model that has used up its daily quota stays locked (and unselectable) until "
        "Google resets it.",
    ),
    "google_fallback_enable": ("Tự động chuyển sang model dự phòng", "Switch to fallback models automatically"),
    "google_fallback_models": ("Model dự phòng (theo thứ tự ưu tiên, cách nhau dấu phẩy)",
                               "Fallback models (in priority order, comma-separated)"),
    "google_fallback_chain": ("Với cách phân biệt người nói đang chọn, app sẽ thử lần lượt: {0}",
                              "With the current speaker recognition method, the app tries in order: {0}"),
    "google_fallback_skipped": ("Bỏ qua vì không hợp với cách phân biệt người nói: {0}",
                                "Skipped as incompatible with the current method: {0}"),
    "google_fallback_retries": ("Quá tải hoặc 429 theo phút: thử lại bao nhiêu lần trước khi đổi model",
                                "Overload or per-minute 429: attempts before switching model"),
    "google_fallback_overload_lock": ("Khóa model quá tải trong (phút, 0 = không khóa)",
                                      "Lock an overloaded model for (minutes, 0 = no lock)"),
    "google_fallback_return": ("Quay lại model chính ngay khi model chính hết khóa",
                               "Return to the main model once it is unlocked"),
    "google_fallback_return_hint": (
        "Nếu tắt, app sẽ dùng model dự phòng cho tới hết tệp (văn phong đồng đều hơn).",
        "When off, the app keeps the fallback model until the end of the file (more consistent style).",
    ),
    "google_fallback_wait_switch": ("Đổi model khi phải chờ hạn mức token/phút lâu hơn (giây, 0 = luôn chờ)",
                                    "Switch model when the per-minute token wait exceeds (s, 0 = always wait)"),
    "google_fallback_max_wait": ("Khi mọi model đều bị khóa: chờ tối đa (phút), lâu hơn thì dừng hàng đợi",
                                 "All models locked: wait at most (minutes), longer than that stops the queue"),
    "google_fallback_proactive": ("Khóa model khi đã gửi đủ số yêu cầu/ngày (không đợi Google báo 429)",
                                  "Lock a model once its daily request limit is reached (do not wait for a 429)"),
    "rb_transcribe": (
        "Model *-transcribe: phân biệt người nói dùng được cách Gemini tự động nhận diện hoặc Kết hợp. Cách Nhận diện "
        "trên máy + Prompt bị khóa (model này không nhận prompt hay tệp kèm).",
        "*-transcribe model: speaker recognition can use Gemini native diarization or Hybrid. On-device + Prompt is "
        "locked (this model accepts no prompt or attachments).",
    ),
    "rb_general": (
        "Model đa năng: phân biệt người nói chỉ dùng được cách Nhận diện trên máy + Prompt. Cách Gemini tự động nhận diện và "
        "Kết hợp bị khóa (tách giọng trên Google cần model *-transcribe).",
        "General model: speaker recognition can only use On-device + Prompt. Gemini native diarization and Hybrid are "
        "locked (cloud speaker separation needs a *-transcribe model).",
    ),
    "rb_auto_switched": (
        "Model {0} không dùng được với cách \"{1}\", nên cách phân biệt người nói đã chuyển sang \"{2}\".",
        "Model {0} does not work with \"{1}\", so speaker recognition was switched to \"{2}\".",
    ),
    "model_kind_transcribe": ("*-transcribe", "*-transcribe"),
    "model_kind_general": ("đa năng", "general"),
    "model_locked_until": ("khóa tới {0} (còn {1}) — {2}", "locked until {0} ({1} left) — {2}"),
    "model_locked_manual": ("khóa tới khi mở khóa thủ công — {0}", "locked until unlocked manually — {0}"),
    "model_locked_short": ("khóa", "locked"),
    "google_mode": ("Chế độ chép lời (model *-transcribe)", "Transcription mode (*-transcribe models)"),
    "google_mode_smart": ("smart — bỏ từ đệm, tự đặt dấu câu", "smart — remove fillers, add punctuation"),
    "google_mode_verbatim": ("verbatim — giữ nguyên từng từ đã nói", "verbatim — every word as spoken"),
    "google_language": ("Mã ngôn ngữ (để trống = tự nhận diện)", "Language codes (empty = auto-detect)"),
    "google_vocabulary": ("Thuật ngữ chuyên ngành, cách nhau dấu phẩy", "Domain-specific terms, comma-separated"),
    "google_prompt_section": ("Prompt (dùng cho model đa năng khi tắt phân biệt người nói — kể cả model dự phòng)",
                              "Prompt (used by general models when speaker recognition is off — fallbacks included)"),
    "google_request_section": ("Gửi yêu cầu", "Requests"),
    "google_store": ("Cho phép Google lưu lại cuộc trao đổi", "Allow Google to store the interaction"),
    "google_delete_remote": ("Xóa tệp trên Google ngay sau khi xong mỗi đoạn",
                             "Delete uploaded files right after each chunk"),
    "google_timeout": ("Chờ tối đa mỗi đoạn (giây)", "Timeout per chunk (seconds)"),
    "google_retries": ("Số lần thử mỗi đoạn khi gặp lỗi tạm thời", "Attempts per chunk on temporary errors"),
    "google_token_limit": ("Hạn mức token/phút cho model chưa khai báo riêng (0 = không giới hạn)",
                           "Tokens per minute for models without a declared limit (0 = no limit)"),
    "google_token_limit_hint": (
        "App tự giãn nhịp gửi các đoạn để không vượt hạn mức và tránh lỗi 429. Hạn mức riêng của từng model "
        "(token/phút, yêu cầu/phút, yêu cầu/ngày) được khai báo ở trang Hạn mức & lượt dùng; model chưa khai báo sẽ "
        "dùng con số này. Nếu đã bật thanh toán, hãy tăng theo hạn mức thật (ai.dev/rate-limit).",
        "The app paces chunk uploads to stay within quota and avoid 429 errors. Per-model limits (tokens/min, "
        "requests/min, requests/day) are set on the Quota & usage page; models without an entry use this number. With "
        "billing enabled, raise it to your real limit (ai.dev/rate-limit).",
    ),

    # ------------------------------------------------------------ nguoi noi
    "nn_title": ("Phân biệt người nói", "Speaker recognition"),
    "nn_section_mode": ("Bật & cách phân biệt người nói", "Enable & method"),
    "nn_enable": ("Đánh dấu người nói trong bản chép lời", "Identify speakers in transcript"),
    "nn_enable_hint": ("Cũng bật/tắt được ngay ở trang Chuyển đổi.",
                       "You can also toggle this on the Transcribe page."),
    "nn_mode_pyannote": ("Nhận diện trên máy + Prompt", "On-device + Prompt"),
    "nn_mode_gemini": ("Gemini tự động nhận diện", "Gemini native diarization"),
    "nn_mode_hybrid": ("Kết hợp (trên máy + Gemini)", "Hybrid (on-device + Gemini)"),
    "nn_mode_pyannote_desc": (
        "Bộ máy nhận diện (native hoặc pyannote) phân tích giọng nói ngay trên máy để lập sơ đồ người nói thống nhất "
        "cho cả buổi ghi âm. Mỗi đoạn được gửi cho model đa năng (ví dụ gemini-3.8-flash) kèm sơ đồ người nói, để bản "
        "chép lời ghi rõ ai đang nói. Tên người nói đồng nhất từ đầu đến cuối và vẫn dùng được từ vựng chuyên ngành. "
        "Chọn và cài bộ máy ở mục Bộ máy nhận diện bên dưới.",
        "The diarization engine (native or pyannote) runs locally to map speakers across the entire session. Each "
        "chunk is sent to a general model (e.g. gemini-3.8-flash) together with the speaker map, so the transcript "
        "names who is talking. Speaker names stay consistent throughout and domain vocabulary still works. Choose and "
        "set up the engine in the Diarization engine section below.",
    ),
    "nn_mode_gemini_desc": (
        "gemini-3.5-transcribe tự phân biệt người nói, không phải cài thêm gì. Hạn chế theo tài liệu của Google: tên "
        "người nói chỉ đúng trong từng đoạn (app gọi người nói lâu nhất của mỗi đoạn là người nói chính, những người "
        "còn lại được đánh số lại theo từng đoạn), từ 3 người trở lên vẫn là tính năng thử nghiệm, bắt buộc chép "
        "nguyên văn và không dùng được từ vựng chuyên ngành.",
        "gemini-3.5-transcribe separates speakers on its own, with nothing extra to install. Limits per Google's "
        "docs: speaker labels only hold within a chunk (the app names the longest speaker of each chunk the main "
        "speaker and renumbers the others per chunk), 3 or more speakers is still experimental, the output is always "
        "verbatim, and custom vocabulary is ignored.",
    ),
    "nn_mode_hybrid_desc": (
        "gemini-3.5-transcribe trả về mốc thời gian của từng từ, bộ máy nhận diện trên máy cho biết lượt nói của cả "
        "buổi, app ghép hai thứ đó ngay trên máy bằng thuật toán của LecturerCleaner. Tên người nói thống nhất cả buổi "
        "và chính xác tới từng từ; bù lại bắt buộc chép nguyên văn và không dùng được từ vựng chuyên ngành. Cần bộ máy "
        "nhận diện đã sẵn sàng (mục bên dưới).",
        "gemini-3.5-transcribe returns per-word timestamps, the local diarization engine supplies speaker turns for "
        "the whole session, and the app merges the two locally with LecturerCleaner's algorithm. Names stay "
        "consistent across the session, down to the word; in exchange the output is always verbatim and custom "
        "vocabulary is ignored. Requires a ready diarization engine (section below).",
    ),
    "nn_req_gemini": ("Sẵn sàng — không cần cài thêm runtime. Model: {0}",
                      "Ready — no extra runtime needed. Model: {0}"),
    "nn_req_ready": ("Sẵn sàng. Model Google: {0}", "Ready. Google model: {0}"),
    "nn_req_missing": ("Chưa sẵn sàng: xem mục Bộ máy nhận diện bên dưới. Model Google: {0}",
                       "Not ready: see the Diarization engine section below. Google model: {0}"),
    "nn_section_env": ("Bộ máy nhận diện", "Diarization engine"),
    "nn_engine": ("Bộ máy tách người nói", "Diarization engine"),
    "nn_engine_native": ("Native (nhẹ, không cần token, khuyên dùng)",
                         "Native (lightweight, no token needed, recommended)"),
    "nn_engine_pyannote": ("pyannote (runtime torch, cần Hugging Face token)",
                           "pyannote (torch runtime, needs a Hugging Face token)"),
    "nn_engine_hint": (
        "Native chạy ngay trong app bằng ONNX, dùng GPU qua DirectML nếu có, không cần mạng hay token. pyannote chạy "
        "trong runtime torch riêng (vài GB) và cần token Hugging Face để tải model.",
        "Native runs inside the app with ONNX, uses the GPU through DirectML when available, and needs no internet or "
        "token. pyannote runs in its own torch runtime (several GB) and needs a Hugging Face token to download the "
        "model.",
    ),
    "nn_env_native_hint": (
        "Lần đầu dùng: nếu còn thiếu tệp nào bên dưới thì bấm Cài đặt runtime, rồi bấm Kiểm tra môi trường.",
        "First time: if any file below is missing, click Install runtime, then click Check environment.",
    ),
    "nn_env_native_module": ("Module guzz_native: {0}", "guzz_native module: {0}"),
    "nn_env_native_ort": ("onnxruntime.dll: {0}", "onnxruntime.dll: {0}"),
    "nn_env_native_seg": ("Model segmentation: {0}", "Segmentation model: {0}"),
    "nn_env_native_emb": ("Model giọng nói CAM++: {0}", "CAM++ voice model: {0}"),
    "nn_cluster_threshold": ("Ngưỡng gộp giọng", "Voice clustering threshold"),
    "nn_cluster_threshold_hint": (
        "Thấp hơn thì tách ra nhiều người hơn, cao hơn thì gộp các giọng giống nhau lại thành một người. Mức {0} đã "
        "được đo trên 32 bài giảng.",
        "Lower splits into more speakers, higher merges similar voices into one speaker. {0} was measured on 32 "
        "lectures.",
    ),
    "nn_env_hint": (
        "pyannote cần torch (vài GB) nên chạy trong một runtime riêng, không cài chung vào Python của app. Lần đầu "
        "dùng: bấm Cài đặt runtime, đồng ý điều khoản model trên Hugging Face, dán token rồi bấm Kiểm tra môi trường.",
        "pyannote needs torch (several GB), so it runs in its own runtime, separate from the app's Python. First "
        "time: click Install runtime, accept the model terms on Hugging Face, paste a token, then click Check "
        "environment.",
    ),
    "nn_env_python": ("Python của runtime: {0}", "Runtime Python: {0}"),
    "nn_env_token": ("Token Hugging Face", "Hugging Face token"),
    "nn_env_model": ("Model đã tải về tại {0}", "Model downloaded to {0}"),
    "nn_btn_check": ("Kiểm tra môi trường", "Check environment"),
    "nn_btn_install": ("Cài đặt runtime", "Install runtime"),
    "nn_btn_open_models": ("Mở thư mục model", "Open model folder"),
    "nn_checking": ("Đang nạp model (với pyannote, lần đầu có thể phải tải về, mất vài phút)...",
                    "Loading the model (with pyannote the first run may download it, a few minutes)..."),
    "nn_check_ok": ("Sẵn sàng: thiết bị {0} ({1}), torch {2}, pyannote {3}.",
                    "Ready: device {0} ({1}), torch {2}, pyannote {3}."),
    "nn_check_ok_native": ("Sẵn sàng: thiết bị {0} ({1}), ONNX Runtime {2}.",
                           "Ready: device {0} ({1}), ONNX Runtime {2}."),
    "nn_check_ok_short": ("Môi trường phân biệt người nói đã sẵn sàng.",
                          "The speaker recognition environment is ready."),
    "nn_check_fail": ("Môi trường chưa sẵn sàng", "Environment not ready"),
    "nn_install_title": ("Cài runtime phân biệt người nói", "Install the speaker recognition runtime"),
    "nn_install_body": (
        "Một cửa sổ PowerShell sẽ tải Python, torch và pyannote.audio về runtime riêng (khoảng 3-5 GB với "
        "bản GPU). Máy không có GPU NVIDIA sẽ tự cài bản CPU. Trong lúc cài, app vẫn dùng được bình thường.",
        "A PowerShell window will download Python, torch and pyannote.audio into a separate runtime (about "
        "3-5 GB for the GPU build). Machines without an NVIDIA GPU get the CPU build. The app stays usable while it "
        "installs.",
    ),
    "nn_install_native_title": ("Cài bộ máy nhận diện native", "Install the native diarization engine"),
    "nn_install_native_body": (
        "Một cửa sổ PowerShell sẽ cài module guzz_native, onnxruntime.dll và hai model ONNX (segmentation và CAM++) "
        "vào runtime của app. Không cần torch hay token Hugging Face. Trong lúc cài, app vẫn dùng được bình thường.",
        "A PowerShell window will install the guzz_native module, onnxruntime.dll and the two ONNX models "
        "(segmentation and CAM++) into the app runtime. No torch or Hugging Face token is needed. The app stays usable "
        "while it installs.",
    ),
    "nn_install_yes": ("Cài đặt", "Install"),
    "nn_install_started": ("Đã mở cửa sổ cài đặt. Cài xong thì bấm Kiểm tra môi trường.",
                           "The installer window is open. When it finishes, click Check environment."),
    "nn_token_section": ("Token Hugging Face", "Hugging Face token"),
    "nn_token_hint": (
        "Model pyannote cần token loại Read và bạn phải bấm đồng ý điều khoản trên trang của model. Token được lưu "
        "riêng trong hồ sơ Windows ({0}); chưa nhập thì app dùng token của lệnh hf auth login nếu có.",
        "pyannote models need a Read token and you must accept the terms on the model page. The token is stored in "
        "your Windows profile ({0}); without one, the app falls back to the hf auth login token if there is one.",
    ),
    "nn_token_placeholder": ("Dán token hf_... vào đây", "Paste your hf_... token here"),
    "nn_btn_save_token": ("Lưu token", "Save token"),
    "nn_btn_delete_token": ("Xoá token", "Delete token"),
    "nn_token_saved": ("Đã lưu token.", "Token saved."),
    "nn_token_status_none": ("Chưa có token.", "No token yet."),
    "nn_token_status_file": ("Đang dùng token đã lưu trong app.", "Using the token saved in the app."),
    "nn_token_status_other": ("Đang dùng token từ {0}.", "Using the token from {0}."),
    "nn_link_accept_terms": ("Đồng ý điều khoản model", "Accept model terms"),
    "nn_link_create_token": ("Tạo token", "Create token"),
    "nn_python": ("Python của runtime", "Runtime Python"),
    "nn_auto": ("tự động", "automatic"),
    "nn_auto_path": ("tự động: {0}", "automatic: {0}"),
    "nn_pyannote_model": ("Model pyannote", "pyannote model"),
    "nn_model_dir": ("Thư mục lưu model (HF_HOME)", "Model folder (HF_HOME)"),
    "nn_offline": ("Chỉ dùng model đã tải về (không kết nối Hugging Face)",
                   "Use only the downloaded model (no Hugging Face connection)"),
    "nn_offline_hint": ("Bật khi máy không có mạng; model phải được tải về từ trước.",
                        "Turn this on for machines without internet; the model must be downloaded beforehand."),
    "nn_device": ("Thiết bị", "Device"),
    "nn_device_auto": ("Tự động (dùng GPU nếu có)", "Automatic (GPU if available)"),
    "nn_device_cuda": ("GPU (native: DirectML, pyannote: NVIDIA CUDA)",
                       "GPU (native: DirectML, pyannote: NVIDIA CUDA)"),
    "nn_device_cpu": ("CPU (chậm hơn nhiều)", "CPU (much slower)"),
    "nn_num_speakers": ("Số người nói chính xác (0 = để tự đoán)", "Exact number of speakers (0 = estimate)"),
    "nn_min_speakers": ("Ít nhất (0 = không giới hạn)", "At least (0 = no limit)"),
    "nn_max_speakers": ("Nhiều nhất (0 = không giới hạn)", "At most (0 = no limit)"),
    "nn_run_on": ("Phân tích giọng nói trên", "Run recognition on"),
    "nn_run_on_clean": ("Âm thanh đã làm sạch", "Cleaned audio"),
    "nn_run_on_original": ("Tệp gốc (giọng ít bị méo hơn)", "Original file (less voice distortion)"),
    "nn_timeout": ("Chờ tối đa mỗi tệp (phút)", "Timeout per file (minutes)"),
    "nn_section_smooth": ("Tối ưu hoá lượt nói", "Speaker turn smoothing & merging"),
    "nn_smooth": ("Tự động ghép nối các lượt nói ngắt quãng", "Merge broken speech turns"),
    "nn_smooth_hint": (
        "Bộ máy nhận diện hay tách giọng người nói chính thành hai người khác nhau khi họ lúc gần lúc xa micro. Quy "
        "tắc 1 trả mảnh ngắn bị kẹp giữa cùng một người về lại người đó; quy tắc 2 trả lượt của người phụ nói quá ít "
        "quanh đó về người nói chính. Đổi lại, một câu hỏi rất ngắn đứng lẻ loi có thể bị gộp vào người nói chính — "
        "thấy mất câu hỏi thì tắt đi.",
        "The diarization engine often splits the main speaker into two people when they move closer to or further "
        "from the mic. "
        "Rule 1 gives short pieces sandwiched by the same speaker back to that speaker; rule 2 gives turns of a "
        "secondary speaker who says very little nearby back to the main speaker. In exchange, a very short isolated "
        "question may be merged into the main speaker — turn this off if questions go missing.",
    ),
    "nn_sandwich_max": ("Quy tắc 1: mảnh kẹp giữa ngắn hơn (giây)", "Rule 1: sandwiched piece shorter than (s)"),
    "nn_sandwich_gap": ("Quy tắc 1: khoảng nghỉ hai bên tối đa (giây)", "Rule 1: max gap on each side (s)"),
    "nn_density_window": ("Quy tắc 2: cửa sổ ± (giây)", "Rule 2: window ± (s)"),
    "nn_density_min": ("Quy tắc 2: người phụ nói ít hơn (giây, 0 = tắt)",
                       "Rule 2: secondary speaker talks less than (s, 0 = off)"),
    "nn_merge_turns": ("Gộp hai lượt liền nhau của cùng một người cách nhau tối đa (giây)",
                       "Merge same-speaker turns closer than (s)"),
    "nn_section_names": ("Đặt tên người nói", "Speaker display names"),
    "nn_name_main": ("Đặt tên cho người nói chính", "Label primary speaker"),
    "nn_name_main_hint": ("Tắt: mọi người đều được đánh số theo thứ tự xuất hiện.",
                          "Off: everyone is numbered by order of appearance."),
    "nn_main_label": ("Tên người nói chính (ví dụ: Giảng viên)", "Primary speaker name (e.g. Lecturer)"),
    "nn_other_label": ("Tiền tố người nói phụ (ví dụ: Người hỏi)", "Secondary speaker prefix (e.g. Questioner)"),
    "nn_generic_label": ("Tiền tố mặc định (ví dụ: Người nói)", "Default speaker prefix (e.g. Speaker)"),
    "nn_names_preview": ("Ví dụ: {0}", "Example: {0}"),
    "nn_section_output": ("Gửi cho Google & định dạng bản chép lời", "Sending to Google & transcript format"),
    "nn_send_map": ("Gửi sơ đồ người nói", "Send the speaker map"),
    "nn_send_map_file": ("Tệp .txt thứ hai kèm âm thanh", "As a second .txt file"),
    "nn_send_map_inline": ("Chèn thẳng vào cuối prompt", "Inline at the end of the prompt"),
    "nn_timestamps": ("Hiển thị mốc thời gian ở đầu mỗi đoạn", "Show timestamp at the beginning of each paragraph"),
    "nn_timestamps_hint": (
        "Mốc thời gian luôn tương ứng chính xác với tệp gốc (kể cả khi đã loại bỏ các khoảng lặng kéo dài).",
        "Timestamps accurately reflect the original recording time, even after silence removal.",
    ),
    "nn_paragraph_template": ("Mẫu đoạn văn ({time} {speaker} {text})",
                              "Paragraph template ({time} {speaker} {text})"),
    "nn_template_sample": ("Hôm nay chúng ta học về cây quyết định.", "Today we'll look at decision trees."),
    "nn_template_preview": ("Xem trước: {0}", "Preview: {0}"),
    "nn_template_invalid": ("Mẫu không hợp lệ: chỉ được dùng {time}, {speaker}, {text}.",
                            "Invalid template: only {time}, {speaker} and {text} are allowed."),
    "nn_para_max": ("Đoạn văn dài tối đa (giây, 0 = không giới hạn)", "Max paragraph length (s, 0 = unlimited)"),
    "nn_para_gap": ("Ngắt đoạn khi im lặng lâu hơn (giây)", "Start a new paragraph after a pause of (s)"),
    "nn_review_marks": ("Đánh dấu [?] các đoạn cần kiểm tra lại", "Flag uncertain segments with [?]"),
    "nn_review_marks_hint": ("Đánh dấu những đoạn dài mà người thứ hai cũng nói khá nhiều, để bạn dễ nghe lại.",
                             "Flags long paragraphs where a second speaker also talks a lot, so you can re-listen."),
    "nn_transcribe_limits": (
        "Model *-transcribe khi phân biệt người nói hoặc trả mốc từng từ: tự chuyển sang chép nguyên văn, bỏ qua từ "
        "vựng chuyên ngành, mỗi đoạn tối đa 30 phút.",
        "*-transcribe models with diarization or word timestamps: forced verbatim, custom vocabulary ignored, at most "
        "30 minutes per chunk.",
    ),
    "nn_prompt_section": ("Prompt cho cách Nhận diện trên máy", "Prompt for the On-device method"),
    "nn_prompt_hint": (
        "{speakers} sẽ được thay bằng tên những người nói trong đoạn. Khi bật mốc thời gian, app tự thêm hướng dẫn "
        "ghi mốc vào cuối prompt.",
        "{speakers} is replaced with the speakers in the chunk. When timestamps are on, the app appends the timestamp "
        "instruction automatically.",
    ),
    "nn_current_model": ("Model đang chọn: {0} ({1}) · model dự phòng hợp lệ: {2}",
                         "Selected model: {0} ({1}) · usable fallbacks: {2}"),
    "nn_no_fallback": ("không có", "none"),
    "nn_btn_change_model": ("Đổi model", "Change model"),
    "nn_modes_locked": ("Đang khoá: {0}. {1}", "Locked: {0}. {1}"),
    "nn_mode_forced": (
        "config.txt đang chọn {0} nhưng cách này không đi được với model {1}; tạm chuyển sang {2}. Bấm Lưu cài đặt để "
        "ghi lại.",
        "config.txt selects {0}, but that method does not work with model {1}; {2} is selected for now. Press Save to "
        "keep it.",
    ),

    # ------------------------------------------------------------ han muc
    "use_title": ("Quản lý hạn mức & lượt dùng", "Quota & usage"),
    "use_subtitle": (
        "Theo dõi số yêu cầu, lượng token, số lỗi và trạng thái khóa của từng model. Model đang khóa sẽ không chọn "
        "được ở các ô chọn model cho tới khi hết khóa (hoặc bấm Mở khóa model). Số liệu này dùng chung với "
        "GoogleAITranscribe: hai app dùng cùng một API key nên Google chỉ tính một hạn mức. Mọi sự kiện ở đây đều "
        "được ghi vào nhật ký (logs\\\\guzz.log).",
        "Requests, token usage, errors and lock status for every model. A locked model can't be selected until its "
        "lock ends (or you press Unlock model). These numbers are shared with GoogleAITranscribe: both apps use the "
        "same API key, so Google counts a single quota. Every event here is also written to the log "
        "(logs\\\\guzz.log).",
    ),
    "use_section_now": ("Trạng thái hiện tại", "Current status"),
    "use_wait_none": ("Hệ thống sẵn sàng, không phải chờ hạn mức.", "Ready — not waiting for any quota."),
    "use_wait_tpm": ("⏳ Đang giãn nhịp, chờ {0} để không vượt hạn mức {1} token/phút của {2}",
                     "⏳ Pacing requests: waiting {0} to stay within {1} tokens/min for {2}"),
    "use_wait_rpm": ("⏳ Đang giãn nhịp, chờ {0} để không vượt hạn mức {1} yêu cầu/phút của {2}",
                     "⏳ Pacing requests: waiting {0} to stay within {1} requests/min for {2}"),
    "use_wait_retry": ("⏳ Chờ {0} rồi thử lại {1} (lỗi: {2})", "⏳ Waiting {0} before retrying {1} ({2} error)"),
    "use_wait_all_locked": ("⏳ Mọi model dùng được đều đang khóa, chờ {0} (tới {1}): {2}",
                            "⏳ Every usable model is locked — waiting {0} (until {1}): {2}"),
    "use_reset": ("Hạn mức theo ngày của Google được tính lại lúc {0} (giờ máy), còn {1}.",
                  "Google's daily quotas reset at {0} (local time), in {1}."),
    "use_chain": ("Thứ tự model sẽ thử: {0}", "Models are tried in this order: {0}"),
    "use_section_models": ("Các model", "Models"),
    "use_col_model": ("Model", "Model"),
    "use_col_status": ("Trạng thái", "Status"),
    "use_col_today": ("Yêu cầu hôm nay", "Requests today"),
    "use_col_tokens_today": ("Token hôm nay", "Tokens today"),
    "use_col_minute": ("Token 60 giây qua", "Tokens (last 60 s)"),
    "use_col_errors": ("Lỗi", "Errors"),
    "use_col_last_error": ("Lỗi gần nhất", "Last error"),
    "use_status_ok": ("Sẵn sàng", "Ready"),
    "use_status_locked": ("Khóa tới {0} (còn {1}) — {2}", "Locked until {0} ({1} left) — {2}"),
    "use_status_locked_manual": ("Khóa tới khi mở khóa bằng tay — {0}", "Locked until manually unlocked — {0}"),
    "use_btn_unlock": ("Mở khóa model", "Unlock model"),
    "use_btn_forget": ("Xóa hạn mức đã tự ghi nhớ", "Reset auto-learned limits"),
    "use_btn_reset_counts": ("Đặt lại bộ đếm trong ngày", "Reset daily counters"),
    "use_btn_open_log": ("Mở trang Nhật ký", "Open Logs page"),
    "use_select_model": ("Hãy chọn một dòng model trước.", "Select a model row first."),
    "use_unlocked": ("Đã mở khóa {0}.", "Unlocked {0}."),
    "use_section_limits": ("Hạn mức của từng model", "Per-model limits"),
    "use_limits_hint": (
        "Hạn mức thật của API key xem ở ai.dev/rate-limit. Số 0 = không giới hạn (trừ khi Google đã báo một con số). "
        "App giãn nhịp gửi theo token/phút và yêu cầu/phút, đồng thời đếm yêu cầu/ngày để khóa model trước khi bị lỗi "
        "429. Model không có dòng riêng ở đây sẽ dùng hạn mức token/phút khai ở trang Google AI Studio "
        "(token_rate_limit).",
        "See your key's real limits at ai.dev/rate-limit. 0 = no limit (unless Google has already reported one). The "
        "app paces requests by tokens/min and requests/min, and counts requests/day so it can lock a model before it "
        "hits a 429. A model with no row here uses the tokens/min limit set on the Google AI Studio page "
        "(token_rate_limit).",
    ),
    "use_col_tpm": ("Token/phút", "Tokens/min"),
    "use_col_rpm": ("Yêu cầu/phút", "Requests/min"),
    "use_col_rpd": ("Yêu cầu/ngày", "Requests/day"),
    "use_col_learned": ("Google đã báo", "Reported by Google"),
    "use_not_declared": ("(chưa khai báo)", "(not declared)"),
    "use_add_model_placeholder": ("Tên model, ví dụ gemini-3.5-flash", "Model name, e.g. gemini-3.5-flash"),
    "use_btn_add": ("Thêm dòng", "Add row"),
    "use_btn_remove_row": ("Bỏ khai báo hạn mức", "Remove declared limits"),
    "use_section_events": ("Lịch sử khóa, đổi model và lỗi", "Lock, switch and error history"),
    "use_btn_clear_events": ("Xóa lịch sử", "Clear history"),
    "use_col_time": ("Thời điểm", "Time"),
    "use_col_event": ("Sự kiện", "Event"),
    "use_col_detail": ("Chi tiết", "Details"),
    "use_ev_khoa": ("Khóa · {0}", "Locked · {0}"),
    "use_ev_mo_khoa": ("Mở khóa", "Unlocked"),
    "use_ev_het_khoa": ("Hết khóa", "Lock ended"),
    "use_ev_doi_model": ("Đổi model {0} → {1}", "Switched model {0} → {1}"),
    "use_ev_loi": ("Lỗi · {0}", "Error · {0}"),
    "use_ev_hoc_han_muc": ("Ghi nhớ hạn mức", "Limit learned"),
    "use_ev_cho": ("Chờ", "Waiting"),
    "use_reason_han_muc_ngay": ("hết hạn mức trong ngày", "daily quota exhausted"),
    "use_reason_han_muc_phut": ("hết hạn mức theo phút", "per-minute quota exhausted"),
    "use_reason_cham_han_muc_ngay": ("đã dùng hết số yêu cầu/ngày", "daily request limit reached"),
    "use_reason_qua_tai": ("Google quá tải (HTTP 5xx)", "overloaded (HTTP 5xx)"),
    "use_reason_khong_ton_tai": ("API key không dùng được model này (HTTP 404)",
                                 "not available to this API key (HTTP 404)"),
    "use_reason_bi_chan": ("bộ lọc của Google chặn đoạn này", "Google's filters blocked this chunk"),
    "use_reason_cho_han_muc": ("model trước phải chờ hạn mức token/phút",
                               "the previous model had to wait for its per-minute quota"),
    "use_reason_uu_tien": ("quay lại model ưu tiên", "back to the preferred model"),
    "use_err_qua_tai": ("quá tải", "overloaded"),
    "use_err_han_muc": ("hạn mức phút", "per-minute quota"),
    "use_err_han_muc_ngay": ("hạn mức ngày", "daily quota"),
    "use_err_bi_chan": ("bị bộ lọc chặn", "blocked by filters"),
    "use_err_model": ("model không tồn tại", "model not found"),
    "use_err_cau_hinh": ("cấu hình / key", "config / key"),
    "use_err_tam_thoi": ("mạng", "network"),
    "use_err_khac": ("khác", "other"),

    # ------------------------------------------------------------ nhat ky
    "logs_title": ("Nhật ký hoạt động", "Logs"),
    "logs_search_placeholder": ("Tìm trong nhật ký...", "Search logs..."),
    "logs_level_all": ("Tất cả", "All"),
    "logs_level_warning": ("Cảnh báo & lỗi", "Warnings & errors"),
    "logs_level_error": ("Chỉ lỗi", "Errors only"),
    "logs_btn_open_file": ("Mở tệp nhật ký", "Open log file"),
    "logs_btn_open_folder": ("Mở thư mục", "Open folder"),
    "logs_btn_clear_view": ("Xoá khung hiển thị", "Clear view"),

    # ------------------------------------------------------------ cai dat
    "set_title": ("Cài đặt", "Settings"),
    "set_section_appearance": ("Giao diện", "Appearance"),
    "set_language": ("Ngôn ngữ giao diện", "Interface language"),
    "set_theme": ("Chủ đề", "Theme"),
    "set_theme_auto": ("Theo Windows", "Follow Windows"),
    "set_theme_light": ("Sáng", "Light"),
    "set_theme_dark": ("Tối", "Dark"),
    "set_accent": ("Màu nhấn", "Accent color"),
    "set_mica": ("Hiệu ứng Mica", "Mica effect"),
    "set_mica_hint": ("Chỉ có trên Windows 11; Windows 10 tự bỏ qua.", "Windows 11 only; ignored on Windows 10."),
    "set_scale": ("Tỷ lệ hiển thị", "Display scaling"),
    "set_scale_auto": ("Theo Windows", "Follow Windows"),
    "set_restart_needed": ("Cần khởi động lại app thì thay đổi mới có tác dụng.",
                           "Restart the app for this change to take effect."),
    "set_log_font": ("Cỡ chữ khung nhật ký (px)", "Log font size (px)"),
    "set_remember_window": ("Nhớ kích thước và vị trí cửa sổ", "Remember window size and position"),
    "set_section_output": ("Tệp bản chép lời", "Transcript output"),
    "set_output_folder": ("Thư mục lưu mặc định", "Output directory"),
    "set_name_template": ("Quy tắc đặt tên tệp", "File naming format"),
    "set_name_preview": (
        "Ví dụ: {0}   ·   Biến: {{name}} tên tệp, {{recorded}} lúc tạo tệp gốc, {{date}} {{time}} lúc chuyển, "
        "{{model}} model đã dùng",
        "Example: {0}   ·   Variables: {{name}} file name, {{recorded}} source file creation time, {{date}} {{time}} "
        "conversion time, {{model}} model used",
    ),
    "set_name_invalid": ("Mẫu không hợp lệ. Biến dùng được: {name} {recorded} {date} {time} {model}",
                         "Invalid template. Available variables: {name} {recorded} {date} {time} {model}"),
    "set_extension": ("Đuôi tệp", "File extension"),
    "set_on_conflict": ("Xử lý khi trùng tên tệp", "Conflict resolution"),
    "set_conflict_number": ("Tự động thêm số thứ tự (tên (2).txt)", "Append index (name (2).txt)"),
    "set_conflict_overwrite": ("Ghi đè tệp cũ", "Overwrite existing file"),
    "set_conflict_skip": ("Bỏ qua (không xử lý lại)", "Skip file"),
    "set_encoding": ("Bảng mã", "Encoding"),
    "set_encoding_utf8": ("UTF-8", "UTF-8"),
    "set_encoding_bom": ("UTF-8 có BOM (Notepad cũ của Windows 10)", "UTF-8 with BOM (older Windows 10 Notepad)"),
    "set_newline": ("Kiểu xuống dòng", "Line endings"),
    "set_newline_crlf": ("Windows (CRLF)", "Windows (CRLF)"),
    "set_newline_lf": ("Unix (LF)", "Unix (LF)"),
    "set_open_when_done": ("Chép lời xong một tệp thì", "When a file is finished"),
    "set_open_nothing": ("Không làm gì", "Do nothing"),
    "set_open_file": ("Mở bản chép lời", "Open the transcript"),
    "set_open_folder": ("Mở thư mục chứa", "Show in folder"),
    "set_header": ("Chèn thông tin tóm tắt ở đầu tệp", "Include header summary"),
    "set_header_hint": (
        "Ghi chú tên tệp gốc, thời gian thực hiện, model sử dụng, tổng thời lượng và thời lượng thoại của từng người.",
        "Details include file name, timestamp, model used, total duration, and speaking time per speaker.",
    ),
    "set_chunk_markers": ("Đánh dấu phân tách giữa các đoạn (\"----- Đoạn 2/15 -----\")",
                          "Insert chunk boundary markers (\"----- Đoạn 2/15 -----\")"),
    "set_chunk_markers_hint": ("Giúp dễ dàng đối chiếu lại với âm thanh của từng đoạn khi cần kiểm tra lại câu chữ.",
                               "Helps locate the matching audio chunk when reviewing transcript accuracy."),
    "set_save_map": ("Lưu kèm bản đồ người nói (.nguoi_noi.txt)", "Also save the speaker map (.nguoi_noi.txt)"),
    "set_save_map_hint": ("Chỉ áp dụng với cách Nhận diện trên máy và Kết hợp.",
                          "Only applies to the On-device and Hybrid methods."),
    "set_save_clean": ("Lưu kèm âm thanh đã lọc (.sach.flac)", "Also save the cleaned audio (.sach.flac)"),
    "set_save_clean_hint": ("Đã cắt bớt khoảng lặng nên ngắn hơn tệp gốc.",
                            "Silence is trimmed, so it is shorter than the original."),
    "set_section_queue": ("Hàng đợi", "Queue"),
    "set_on_error": ("Khi một tệp gặp lỗi", "When a file fails"),
    "set_on_error_continue": ("Bỏ qua và làm tiếp tệp sau", "Continue with the next file"),
    "set_on_error_stop": ("Dừng cả hàng đợi", "Stop the whole queue"),
    "set_notify": ("Thông báo khi xong hàng đợi", "Notify when the queue finishes"),
    "set_notify_hint": ("Nháy nút app trên thanh tác vụ, và hiện thông báo nếu bạn đang ở cửa sổ khác.",
                        "Flashes the taskbar button, and shows a notification if another window is active."),
    "set_sound": ("Phát âm báo khi xong hàng đợi", "Play a sound when the queue finishes"),
    "set_keep_awake": ("Ngăn máy tính vào chế độ ngủ khi đang xử lý", "Prevent sleep mode while processing"),
    "set_keep_awake_hint": ("Màn hình vẫn có thể tắt bình thường theo thiết lập của Windows để tiết kiệm pin.",
                            "The display may still turn off per Windows settings to conserve energy."),
    "set_remember_folder": ("Hộp thoại chọn tệp mở lại thư mục lần trước",
                            "File dialog reopens the last folder used"),
    "set_open_dialog_folder": ("Thư mục mở sẵn khi chọn tệp", "Default folder for the file dialog"),
    "set_open_dialog_folder_placeholder": ("Để trống = Downloads", "Empty = Downloads"),
    "set_subfolders": ("Thêm cả thư mục thì lấy luôn tệp trong thư mục con",
                       "Adding a folder also includes its subfolders"),
    "set_accepted_ext": ("Đuôi tệp âm thanh được nhận", "Accepted audio extensions"),
    "set_section_system": ("Hệ thống", "System"),
    "set_temp_folder": ("Thư mục tạm", "Temp folder"),
    "set_temp_placeholder": ("Để trống = tmp trong thư mục dữ liệu", "Empty = tmp in the data folder"),
    "set_temp_usage": ("{0} — {1} thư mục, {2:.1f} MB", "{0} — {1} folders, {2:.1f} MB"),
    "set_btn_clean_temp": ("Dọn thư mục tạm", "Clean temp folder"),
    "set_btn_open_temp": ("Mở", "Open"),
    "set_temp_cleaned": ("Đã xoá {0} thư mục tạm.", "Removed {0} temp folders."),
    "set_delete_temp": ("Xong một tệp thì xoá thư mục tạm của tệp đó",
                        "Delete a file's temp folder when it finishes"),
    "set_delete_temp_hint": (
        "Nếu lỗi giữa chừng thì thư mục tạm luôn được giữ lại, để lần sau làm tiếp mà không phải gửi lại các đoạn đã "
        "xong.",
        "On errors the temp folder is always kept, so the next run resumes without resending finished chunks.",
    ),
    "set_ffmpeg": ("ffmpeg.exe", "ffmpeg.exe"),
    "set_ffmpeg_using": ("Đang dùng: {0}", "Using: {0}"),
    "set_log_level": ("Mức chi tiết nhật ký", "Log detail level"),
    "set_log_info": ("Bình thường (INFO)", "Normal (INFO)"),
    "set_log_debug": ("Chi tiết (DEBUG, ghi cả yêu cầu gửi Google)",
                      "Detailed (DEBUG, also logs requests sent to Google)"),
    "set_log_size": ("Dung lượng mỗi tệp nhật ký (MB)", "Size per log file (MB)"),
    "set_log_count": ("Số tệp nhật ký cũ giữ lại", "Old log files to keep"),
    "set_section_about": ("Thông tin & dữ liệu", "About & data"),
    "set_about_data": ("Thư mục dữ liệu: {0}", "Data folder: {0}"),
    "set_about_chung": ("Dùng chung với GoogleAITranscribe (nhật ký, hạn mức): {0}",
                        "Shared with GoogleAITranscribe (logs, quota): {0}"),
    "set_about_runtime": ("Runtime: {0}  (python {1} · phân biệt người nói {2} · ffmpeg {3})",
                          "Runtime: {0}  (python {1} · speaker recognition {2} · ffmpeg {3})"),
    "set_btn_open_data": ("Mở thư mục dữ liệu", "Open data folder"),
    "set_btn_open_config": ("Mở config.txt", "Open config.txt"),
    "set_btn_restart": ("Khởi động lại", "Restart"),
    "set_btn_reset": ("Khôi phục cài đặt gốc", "Reset settings"),
    "set_reset_title": ("Khôi phục cài đặt gốc?", "Reset all settings?"),
    "set_reset_body": (
        "config.txt sẽ được thay bằng bản mặc định (bản cũ giữ lại thành config.txt.<ngày giờ>.bak) và app khởi động "
        "lại. API key, token và các prompt không bị xoá.",
        "config.txt is replaced with the default (the old one is kept as config.txt.<timestamp>.bak) and the app "
        "restarts. Your API key, token and prompts are kept.",
    ),
}


class _Translator(QObject):
    retranslate = Signal(str)


translator = _Translator()


def set_language(code: str):
    global current_language
    if code not in ("vi", "en"):
        code = "vi"
    current_language = code
    translator.retranslate.emit(code)


def tr(key: str, *params) -> str:
    pair = _TABLE.get(key)
    if not pair:
        return key
    text = pair[0] if current_language == "vi" else pair[1]
    return text.format(*params) if params else text
