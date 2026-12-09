#include "json-schema-to-grammar.h"
#include "llama-grammar.h"
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>

int main(int argc, char **argv) {
    try {
        if (argc != 3) throw std::runtime_error("Usage: probe SCHEMA.json CASES.tsv");
        std::ifstream input(argv[1]);
        if (!input) throw std::runtime_error("Missing schema");
        std::stringstream buffer;
        buffer << input.rdbuf();
        const auto schema = common_json::parse(buffer.str());
        const auto grammar = json_schema_to_grammar(schema, true);
        const auto default_grammar = json_schema_to_grammar(schema);
        if (default_grammar != grammar) throw std::runtime_error("Default runtime conversion differs from tested GBNF conversion");
        llama_grammar_parser parser;
        if (!parser.parse(grammar.c_str())) throw std::runtime_error("Converted grammar rejected by runtime parser");
        std::ofstream output(std::string(argv[1]) + ".gbnf");
        output << grammar;
        output.close();
        std::ifstream cases(argv[2]);
        if (!cases) throw std::runtime_error("Missing cases");
        std::string line;
        int passed = 0, accepted = 0, rejected = 0;
        while (std::getline(cases, line)) {
            if (line.size() < 3 || line[1] != '\t') throw std::runtime_error("Malformed case");
            const bool expected = line[0] == '1';
            std::unique_ptr<llama_grammar, decltype(&llama_grammar_free_impl)> state(
                llama_grammar_init_impl(nullptr, grammar.c_str(), "root", false, nullptr, 0, nullptr, 0),
                llama_grammar_free_impl);
            if (!state) throw std::runtime_error("Runtime could not initialize grammar");
            // Fixtures contain only ASCII JSON encodings; no tokenizer/model is needed.
            for (std::size_t i = 2; i < line.size(); ++i) {
                if (static_cast<unsigned char>(line[i]) > 127) throw std::runtime_error("Expected ASCII JSON fixture");
                llama_grammar_accept(state.get(), static_cast<unsigned char>(line[i]));
                if (llama_grammar_get_stacks(state.get()).empty()) break;
            }
            bool actual = false;
            for (const auto &stack : llama_grammar_get_stacks(state.get())) if (stack.empty()) actual = true;
            if (actual != expected) throw std::runtime_error("Unexpected decoder acceptance: " + line);
            ++passed;
            if (actual) ++accepted; else ++rejected;
        }
        std::cout << "{\"grammar_bytes\":" << grammar.size() << ",\"grammar_rules\":" << parser.rules.size()
                  << ",\"cases_passed\":" << passed << ",\"valid_accepted\":" << accepted
                  << ",\"invalid_rejected\":" << rejected << ",\"default_decoder_matches_gbnf\":true,\"model_loaded\":false,\"inference_requests\":0}\n";
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
