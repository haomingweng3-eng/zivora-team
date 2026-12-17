#include <jni.h>
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <vector>
#include <unistd.h>
#include "llama.h"
#include "chat.h"
#include "ggml-backend.h"

// The native instance belongs to the phone app. No server, sockets or remote tools.
namespace {
using Model = std::unique_ptr<llama_model, decltype(&llama_model_free)>;
using Context = std::unique_ptr<llama_context, decltype(&llama_free)>;
std::mutex gate;
Model model(nullptr, llama_model_free);
Context ctx(nullptr, llama_free);
common_chat_templates_ptr chat;
std::atomic_bool stopped(false);
std::vector<llama_token> prefix;
std::string loaded;

std::string bytes(JNIEnv *env, jbyteArray data) {
    std::string result(env->GetArrayLength(data), '\0');
    env->GetByteArrayRegion(data, 0, result.size(), reinterpret_cast<jbyte*>(result.data()));
    return result;
}

void open_model(const std::string &libs, const std::string &path, jlong offset) {
    static std::once_flag init;
    std::call_once(init, [&]() {
        llama_log_set([](ggml_log_level, const char *, void *) {}, nullptr);
        ggml_backend_load_all_from_path(libs.c_str());
        llama_backend_init();
    });
    if (ctx && path == loaded) return;
    chat.reset();
    prefix.clear();
    ctx.reset();
    model.reset();
    auto params = llama_model_default_params();
    params.n_gpu_layers = 0;
    params.load_mode = LLAMA_LOAD_MODE_MMAP;
    params.use_extra_bufts = false; // keep a single file-backed copy on small phones
    // llama.cpp can mmap an aligned GGUF within a larger file. The demo APK
    // stores this asset uncompressed so first launch needs no download or copy.
    if (offset > 0) {
        std::unique_ptr<FILE, decltype(&fclose)> apk(fopen(path.c_str(), "rb"), fclose);
        if (!apk || fseeko(apk.get(), offset, SEEK_SET)) throw std::runtime_error("Cannot seek APK asset");
        model.reset(llama_model_load_from_file_ptr(apk.get(), params));
    } else {
        model.reset(llama_model_load_from_file(path.c_str(), params));
    }
    if (!model) throw std::runtime_error("Cannot load GGUF");
    auto c = llama_context_default_params();
    chat = common_chat_templates_init(model.get(), "");
    c.n_ctx = 4096;
    c.n_batch = c.n_ubatch = 128;
    c.n_outputs_max = 1; // the last token of each batch is the only one scored
    c.n_threads = c.n_threads_batch = std::clamp<int>(sysconf(_SC_NPROCESSORS_ONLN), 1, 4);
    ctx.reset(llama_init_from_model(model.get(), c));
    if (!ctx) throw std::runtime_error("Cannot allocate inference context");
    loaded = path;
}

std::string infer(const std::string &request, int limit) {
    const auto *vocab = llama_model_get_vocab(model.get());
    const auto body = common_json::parse(request);
    common_chat_templates_inputs inputs;
    inputs.messages = common_chat_msgs_parse_oaicompat(body.at("messages"));
    inputs.tools = common_chat_tools_parse_oaicompat(body.at("tools"));
    inputs.enable_thinking = false;
    inputs.chat_template_kwargs["enable_thinking"] = "false";
    common_chat_session session(chat.get(), vocab, inputs);
    std::vector<llama_token> tokens(llama_n_ctx(ctx.get()));
    int n = 0;
    for (const auto &part : session.prompt().parts) {
        if (part.text.empty()) continue;
        int count = llama_tokenize(vocab, part.text.data(), part.text.size(), tokens.data()+n,
                                   tokens.size()-n, n == 0, !part.is_input());
        if (count < 0 || n+count+limit > (int)tokens.size()) throw std::runtime_error("本轮资料过长，请减少引用或新建对话");
        n += count;
    }
    if (n < 1) throw std::runtime_error("没有可处理的内容");
    std::unique_ptr<llama_batch_ext, decltype(&llama_batch_ext_free)> batch(
        llama_batch_ext_init(ctx.get()), llama_batch_ext_free);
    int pos = 0;
    // Tool results often extend the same conversation. Reuse only a complete matching prefix
    // (hybrid recurrent models cannot roll a partial state back safely).
    if (!prefix.empty() && prefix.size() < n && std::equal(prefix.begin(), prefix.end(), tokens.begin())) {
        pos = prefix.size();
    } else {
        llama_memory_clear(llama_get_memory(ctx.get()), true);
    }
    prefix.clear();
    auto decode = [&](const llama_token *input, int count) {
        if (stopped) throw std::runtime_error("已停止");
        llama_batch_ext_clear(batch.get());
        for (int i = 0; i < count; i++, pos++) {
            int j = llama_batch_ext_add_token(batch.get(), 0, input[i]);
            if (j < 0) throw std::runtime_error("Invalid batch");
            llama_batch_ext_set_pos(batch.get(), j, &pos);
            llama_batch_ext_set_output_logits(batch.get(), j, i == count - 1);
        }
        if (llama_process(ctx.get(), LLAMA_PROCESS_TYPE_DECODE, batch.get()) != 0)
            throw std::runtime_error("Decode failed");
    };
    while (pos < n) decode(tokens.data() + pos, std::min(128, n - pos));
    std::unique_ptr<llama_sampler, decltype(&llama_sampler_free)> sampler(
        llama_sampler_init_greedy(), llama_sampler_free);
    common_chat_input output;
    for (int i = 0; i < limit; ++i) {
        llama_token t = llama_sampler_sample(sampler.get(), ctx.get(), -1);
        if (llama_vocab_is_eog(vocab, t)) break;
        char buf[2048];
        int len = llama_token_to_piece(vocab,t,buf,sizeof(buf),0,true);
        if (len < 0) throw std::runtime_error("无法读取模型结果");
        output.append(std::string(buf,len),t);
        tokens[pos] = t;
        if (i+1 < limit) decode(&t,1);
    }
    auto result = session.finish(output).to_json_oaicompat();
    prefix.assign(tokens.begin(),tokens.begin()+pos);
    return result.dump();
}
}

extern "C" JNIEXPORT jbyteArray JNICALL
Java_com_phonework_grokbot_PocketModel_generate(JNIEnv *env, jobject, jbyteArray libs,
        jbyteArray path, jlong offset, jbyteArray prompt, jint limit) {
    std::lock_guard<std::mutex> lock(gate);
    try {
        stopped = false;
        open_model(bytes(env, libs), bytes(env, path), offset);
        auto answer = infer(bytes(env, prompt), limit);
        auto result = env->NewByteArray(answer.size());
        env->SetByteArrayRegion(result, 0, answer.size(), reinterpret_cast<const jbyte*>(answer.data()));
        return result;
    } catch (const std::exception &ex) {
        env->ThrowNew(env->FindClass("java/lang/IllegalStateException"), ex.what());
        return nullptr;
    }
}

extern "C" JNIEXPORT void JNICALL
Java_com_phonework_grokbot_PocketModel_cancel(JNIEnv *, jobject) {
    stopped = true;
}

extern "C" JNIEXPORT void JNICALL
Java_com_phonework_grokbot_PocketModel_release(JNIEnv *, jobject) {
    std::lock_guard<std::mutex> lock(gate);
    prefix.clear();
    chat.reset();
    ctx.reset();
    model.reset();
}
