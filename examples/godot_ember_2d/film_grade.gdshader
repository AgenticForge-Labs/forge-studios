shader_type canvas_item;
render_mode unshaded;

uniform sampler2D screen : hint_screen_texture, repeat_disable, filter_linear;

float grain(vec2 pixel) {
	return fract(sin(dot(pixel, vec2(12.9898, 78.233))) * 43758.5453);
}

void fragment() {
	vec2 uv = SCREEN_UV;
	vec3 frame = texture(screen, uv).rgb;
	vec2 offset = (uv - vec2(0.53, 0.48)) * vec2(1.12, 1.0);
	float edge = smoothstep(0.24, 0.65, length(offset));
	frame *= mix(vec3(1.02, 1.01, 0.99), vec3(0.81, 0.84, 0.87), edge);
	frame += (grain(FRAGCOORD.xy) - 0.5) * 0.021;
	COLOR = vec4(frame, 1.0);
}
