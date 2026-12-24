import aikido_zen

# Start Zen before app imports so its background process does not inherit their memory.
aikido_zen.protect()

import os
import threading
import time

from aikido_zen import set_user
from aikido_zen.errors import AikidoException
from aikido_zen.middleware import AikidoFlaskMiddleware
from flask import Flask, render_template, send_from_directory, request, jsonify
from werkzeug.exceptions import HTTPException
from flaskr.database import DatabaseHelper
from flaskr.helpers import Helpers

from flaskr.test_llm import test_llm
from flaskr.user_middleware import UserMiddleware

STORED_SSRF_URLS = (
    "http://evil-stored-ssrf-hostname/latest/api/token",
    "http://metadata.google.internal/latest/api/token",
    "http://metadata.goog/latest/api/token",
    "http://169.254.169.254/latest/api/token",
    "http://evil-stored-ssrf-hostname./latest/api/token",
    "http://metadata.google.internal./latest/api/token",
    "http://metadata.goog./latest/api/token",
)


def create_app(test_config=None):
    # create and configure the app
    app = Flask(
        __name__,
        instance_relative_config=True,
        static_folder="resources",
        template_folder="resources",
    )

    @app.errorhandler(AikidoException)
    def handle_aikido_exception(error):
        return f"Error: {error}", 500

    # Flask's default handling can retain requests; convert HTTP errors to responses.
    # QA expects 500 for Zen blocks and 400 for other server errors.
    @app.errorhandler(HTTPException)
    def handle_http_exception(error):
        if request.routing_exception is error:
            request.routing_exception = None
        if original_exception := getattr(error, "original_exception", None):
            error.description = str(original_exception)
        if error.code >= 500:
            error.code = 400
        return f"Error: {error.description}", error.code, error.get_headers(request.environ)

    # Add zen middleware
    app.wsgi_app = AikidoFlaskMiddleware(app.wsgi_app)

    # Add user middleware
    app.wsgi_app = UserMiddleware(app.wsgi_app)

    # Routes
    @app.route('/', methods=['GET'])
    def home():
        return render_template('index.html')

    @app.route('/pages/execute', methods=['GET'])
    def pages_execute():
        return render_template('execute_command.html')

    @app.route('/pages/create', methods=['GET'])
    def pages_create():
        return render_template('create.html')

    @app.route('/pages/request', methods=['GET'])
    def pages_request():
        return render_template('request.html')

    @app.route('/pages/read', methods=['GET'])
    def pages_read():
        return render_template('read_file.html')

    @app.route('/test_ratelimiting_1', methods=['GET'])
    def test_ratelimiting_1():
        return "Request successful (Ratelimiting 1)"

    @app.route('/test_ratelimiting_2', methods=['GET'])
    def test_ratelimiting_2():
        return "Request successful (Ratelimiting 2)"

    @app.route('/test_bot_blocking', methods=['GET'])
    def test_bot_blocking():
        return "Hello World! Bot blocking enabled on this route."

    @app.route('/test_user_blocking', methods=['GET'])
    def test_user_blocking():
        return "Hello User with id: %s" % (request.headers.get('user'))

    @app.route('/api/custom-event', methods=['GET'])
    def custom_event():
        try:
            count = int(request.args.get('count', '1'))
        except ValueError:
            return "count must be an integer between 1 and 100", 400
        if not 1 <= count <= 100:
            return "count must be an integer between 1 and 100", 400

        for _ in range(count):
            aikido_zen.track('user.login_failed')
        return "Events tracked"

    class CreateRequest:
        def __init__(self, data):
            self.name = data.get('name')

    class CommandRequest:
        def __init__(self, data):
            self.user_command = data.get('userCommand')

    class RequestRequest:
        def __init__(self, data):
            self.url = data.get('url')

    class RequestDifferentPortRequest:
        def __init__(self, data):
            self.url = data.get('url')
            self.port = data.get('port')

    @app.route('/clear', methods=['GET'])
    def clear():
        DatabaseHelper.clear_all()
        return "Cleared successfully."

    @app.route('/api/pets/', methods=['GET'])
    def get_pets():
        pets = DatabaseHelper.get_all_pets()
        return jsonify(pets)

    @app.route('/api/pets/<id>', methods=['GET'])
    def get_pet_by_id(id):
        pet = DatabaseHelper.get_pet_by_id(id)
        if pet:
            return jsonify(pet)
        return jsonify({"error": "Pet not found"}), 404

    @app.route('/api/create', methods=['POST'])
    def create_pet():
        data = request.get_json()
        create_request = CreateRequest(data)
        DatabaseHelper.create_pet_by_name(create_request.name)
        return "Success!"

    @app.route('/api/create-form', methods=['POST'])
    def create_pet_form():
        name = request.form.get('name')
        if not name:
            return "Invalid request", 400
        DatabaseHelper.create_pet_by_name(name)
        return "Success!"

    @app.route('/api/execute', methods=['POST'])
    def execute_command_post():
        data = request.get_json()
        command_request = CommandRequest(data)
        result = Helpers.execute_shell_command(command_request.user_command)
        return result

    @app.route('/api/execute/<command>', methods=['GET'])
    def execute_command_get(command):
        result = Helpers.execute_shell_command(command)
        return result

    @app.route('/api/request', methods=['POST'])
    def make_request():
        data = request.get_json()
        request_data = RequestRequest(data)
        response = Helpers.make_http_request(request_data.url)
        return response

    @app.route('/api/request2', methods=['POST'])
    def make_request2():
        data = request.get_json()
        request_data = RequestRequest(data)
        response = Helpers.make_http_request(request_data.url)  # Using same method as request1 since we don't need OkHttp
        return response

    @app.route('/api/request_different_port', methods=['POST'])
    def make_request_different_port():
        data = request.get_json()
        request_data = RequestDifferentPortRequest(data)
        response = Helpers.make_http_request_different_port(request_data.url, request_data.port)
        return response

    @app.route('/api/stored_ssrf', methods=['POST'])
    def make_stored_ssrf_request():
        data = request.get_json(silent=True) or {}
        url_index = data.get('urlIndex', 0)
        return Helpers.make_http_request(
            STORED_SSRF_URLS[url_index % len(STORED_SSRF_URLS)]
        )

    @app.route('/api/stored_ssrf_2', methods=['POST'])
    def make_stored_ssrf_request_without_context():
        def make_request_after_response():
            # Run after the response to exercise SSRF without a request context.
            time.sleep(10)
            Helpers.make_http_request(STORED_SSRF_URLS[0])

        threading.Thread(target=make_request_after_response, daemon=True).start()
        return "Request successful (Stored SSRF 2)"

    @app.route('/api/read', methods=['GET'])
    def read_file():
        file_path = request.args.get('path')
        content = Helpers.read_file(file_path)
        return content

    @app.route('/api/read2', methods=['GET'])
    def read_file2():
        file_path = request.args.get('path')
        content = Helpers.read_file2(file_path)
        return content

    @app.route('/test_llm', methods=['POST'])
    def test_llm_route():
        return test_llm()

    # Static files
    @app.route('/<path:path>', methods=['GET'])
    def send_report(path):
        # Using request args for path will expose you to directory traversal attacks
        return send_from_directory('resources/public', path)

    return app
