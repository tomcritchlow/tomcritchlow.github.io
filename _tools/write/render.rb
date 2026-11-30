# Markdown to HTML for the writing app's preview, using the engine and settings Jekyll uses for the site.
# Reads one JSON object per line on stdin ({"md": "..."}), writes one per line on stdout ({"html": "..."}).
require 'bundler/setup' # the site's own gem versions, from the Gemfile
require 'json'
require 'kramdown'
gfm = begin
  require 'kramdown-parser-gfm'
  true
rescue LoadError
  false
end
STDOUT.sync = true
STDIN.each_line do |line|
  html = begin
    md = JSON.parse(line)['md'].to_s
    Kramdown::Document.new(md, input: gfm ? 'GFM' : 'kramdown', hard_wrap: false, auto_ids: true,
                               footnote_nr: 1, entity_output: 'as_char', smart_quotes: 'lsquo,rsquo,ldquo,rdquo').to_html
  rescue StandardError => e
    "<p><em>Could not render: #{e.class}</em></p>"
  end
  puts JSON.generate(html: html)
end
